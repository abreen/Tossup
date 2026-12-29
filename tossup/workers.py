"""Run the installed clients. The board handles their permission prompts."""

import json
import os
import re
import subprocess
import sys
import threading
import time
from contextlib import suppress
import tomllib
from pathlib import Path

import psutil

from .cli import check_servers, tool_name
from .core import Refused
from .projects import COMMON, git


def interpreter():
    return (
        str(Path(sys.executable).with_name("python.exe"))
        if os.name == "nt"
        else sys.executable
    )


def hooks(client, settings, home):
    check_servers(settings["servers"], client)
    servers = sorted(set(map(tool_name, ["tossup", *settings["servers"]])))
    names = "|".join(servers).replace("_", "[-_]")
    # Isolated, so a project cannot supply its own tossup package.
    command = f'"{interpreter()}" -I -m tossup.cli hook "{home}"'
    if client == "codex" and os.name == "nt":
        command = "& " + command
    if client == "antigravity":
        command += " antigravity"  # Even an unreadable event needs its kind of answer.
        run = [dict(type="command", command=command, timeout=60)]
        tools = [dict(matcher=f"^(call_mcp_tool|mcp_({names})_.*)$", hooks=run)]
        return dict(PreToolUse=tools, PostToolUse=tools, PreInvocation=run, Stop=run)
    events = ["PreToolUse", "PostToolUse"]
    if client == "claude":
        events.append("PostToolUseFailure")
    run = [dict(type="command", command=command, timeout=60)]
    result = {k: [dict(matcher=f"^mcp__({names})__", hooks=run)] for k in events}
    # Codex allows a session end hook three seconds. The release continues without it.
    end = dict(run[0], timeout=3) if client == "codex" else run[0]
    if client == "claude":  # Only it can refuse a call when the hook itself fails.
        result["PreToolUse"][0]["hooks"] = [dict(run[0], onFailure="block")]
    result["SessionEnd"] = [dict(hooks=[end])]
    result["Stop"] = result["SubagentStop"] = [dict(hooks=run)]
    return result


def draft_tool(api, board, who):
    @api.tool()
    def draft_task(title: str, brief: str, model: str = "") -> int:
        """Add a task to this project's Backlog, for the operator to start."""
        return board.add(
            board.projects.find(who()[1])["name"], title, brief, model, "agent"
        )


def worker_tools(api, board, key, root):
    def current():
        for t in board.tasks():
            if t["run"] == key and t["tree"] == str(root):
                return t

    if not current():
        return

    @api.tool()
    def task_read() -> dict:
        """This worker's task and its history."""
        t = current()
        with board.c.transaction() as db:
            return dict(
                task=t,
                history=[
                    dict(r)
                    for r in db.execute(
                        "SELECT * FROM history WHERE task=?", (t["id"],)
                    )
                ],
            )

    @api.tool()
    def task_note(text: str, files: list[str] | None = None) -> str:
        """Add a note to the task, with images, recordings or text files from the worktree."""
        t = current()
        for file in files or []:
            board.attach(t["id"], root, file)
        board.report(key, "Note", text)
        return "recorded"

    @api.tool()
    def task_insist(reason: str) -> str:
        """Ask the operator to reconsider the last denial for one matching retry."""
        decision, why = board.insist(key, reason)
        return decision + " " + (why or "")

    @api.tool()
    def task_ask(question: str) -> str:
        """Ask the operator, then stop. The reply starts the next run of this conversation."""
        board.report(key, "Needs you", question)
        return "Stop now. The operator can resume this session."

    @api.tool()
    def task_reject(reason: str) -> str:
        """Return a task that cannot be done as written to the Backlog, then stop."""
        board.report(key, "Backlog", reason)
        return "Returned for editing"

    @api.tool()
    def task_finish(summary: str) -> str:
        """Commit the work and release all resources before requesting review."""
        board.report(key, "Review", summary)
        return "Submitted for review"

    @api.tool()
    def approve(tool_name: str, input: dict, tool_use_id: str = "") -> dict:
        """For Claude Code's own permission requests, not for agents."""
        decision, reason = board.ask(
            key, dict(tool=tool_name, input=input, id=tool_use_id)
        )
        if decision == "allow":
            return dict(behavior="allow", updatedInput=input)
        return dict(behavior="deny", message=reason or "Denied")


def toml(value):
    if isinstance(value, dict):
        return "{" + ",".join(toml(k) + "=" + toml(v) for k, v in value.items()) + "}"
    if isinstance(value, list):
        return "[" + ",".join(map(toml, value)) + "]"
    # TOML has no surrogate pairs, unlike JSON.
    return re.sub(
        r"[^\x00-\x7e]",
        lambda m: f"\\U{ord(m[0]):08X}",
        json.dumps(value, ensure_ascii=False),
    )


def toml_key(name):
    return name if re.fullmatch(r"[a-zA-Z0-9_-]+", name) else toml(name)


def toml_item(name, value, equals=" = "):
    text = toml(value)
    try:
        tomllib.loads("value = " + text)
    except tomllib.TOMLDecodeError as error:
        raise Refused(f"Codex cannot read {name} in native: {error}") from None
    return name + equals + text


def native_servers(settings, agent, home):
    servers = {name: dict(cfg) for name, cfg in settings.get("native", {}).items()}
    if set(servers) - settings["servers"].keys():
        raise Refused("Map native servers before use")
    servers["tossup"] = dict(
        command=interpreter(), args=["-I", "-m", "tossup.cli", "mcp", str(home)]
    )
    if agent == "claude":
        for cfg in servers.values():
            if "url" in cfg:
                cfg.setdefault("type", "http")
    elif agent == "codex":
        for name in servers:
            if not re.fullmatch(r"[a-zA-Z0-9_:@/.-]+", name):
                raise Refused(
                    f'Rename the server "{name}" to use it in Codex, which allows only letters, digits and _:@/.- in names'
                )
        for cfg in servers.values():  # Opening an application can include a build.
            cfg.setdefault("tool_timeout_sec", 3600)
    elif agent == "antigravity":
        for cfg in servers.values():
            cfg.setdefault("timeoutSeconds", 3600)
    else:
        raise Refused("Unknown client")
    return servers


def client_config(settings, agent, home):
    """Entries for a client's own configuration, covering sessions Tossup does not start."""
    servers = native_servers(settings, agent, home)
    if agent == "claude":
        return json.dumps(
            dict(hooks=hooks(agent, settings, home), mcpServers=servers), indent=2
        )
    if agent == "antigravity":
        files = {
            "hooks.json": dict(tossup=hooks(agent, settings, home)),
            "mcp_config.json": dict(mcpServers=servers),
        }
        return json.dumps(files, indent=2)
    lines = ["[hooks]"]
    lines += [toml_item(k, v) for k, v in hooks(agent, settings, home).items()]
    for name, cfg in servers.items():
        lines += ["", f"[mcp_servers.{toml_key(name)}]"]
        lines += [toml_item(toml_key(k), v) for k, v in cfg.items()]
    return "\n".join(lines)


def connections(settings, agent, home):
    if agent == "antigravity":
        # It takes hooks only from files, so its workers have their own Antigravity folder.
        folder = Path(home) / "antigravity"
        (folder / "config").mkdir(parents=True, exist_ok=True)
        # The operator's own instructions still apply.
        rules = Path.home() / ".gemini" / "GEMINI.md"
        files = {"GEMINI.md": rules.read_text("utf8") if rules.is_file() else ""}
        for name, body in json.loads(client_config(settings, agent, home)).items():
            files["config/" + name] = json.dumps(body, indent=2)
        for name, text in files.items():
            file = folder / name
            # Another worker may be reading it.
            if not file.is_file() or file.read_text("utf8") != text:
                file.write_text(text, "utf8")
        return ["--gemini-dir", str(folder)]
    servers = native_servers(settings, agent, home)
    if agent == "claude":
        return [
            "--settings",
            json.dumps(dict(hooks=hooks(agent, settings, home))),
            "--mcp-config",
            json.dumps(dict(mcpServers=servers)),
        ]
    if dotted := [name for name in servers if "." in name]:
        # Its command line splits names at each dot, even inside quotes.
        raise Refused(f'Rename the server "{dotted[0]}" to use it in Codex workers')
    servers["tossup"]["env_vars"] = ["TOSSUP_HOME", "TOSSUP_ROOT", "TOSSUP_SESSION"]
    flags = []
    for section, items in [
        ("hooks", hooks(agent, settings, home)),
        ("mcp_servers", servers),
    ]:
        for k, v in items.items():
            flags.extend(["-c", toml_item(f"{section}.{k}", v, "=")])
    return flags


def kill(known, apps=()):
    """Stop processes and their children, except applications a Tossup server opened. Each is
    known by its ID and creation time. Return those still running."""
    alive, family = [], {}
    for pid, born in known:
        with suppress(psutil.NoSuchProcess):
            p = psutil.Process(pid)
            if p.create_time() == born:  # Windows reuses process IDs.
                alive.append(p)
    if not alive:  # An application that cannot be checked matters only if it could be closed.
        return []
    keep = {p.pid for app in apps if hasattr(app, "process") and (p := app.process())}

    def collect(p):
        if p.pid in keep:
            return
        try:
            family[p] = p.create_time()
            children = p.children()
        except psutil.NoSuchProcess:  # The others still have to stop.
            return
        for child in children:
            collect(child)

    for p in alive:
        collect(p)
    for p in family:
        with suppress(psutil.Error):
            p.kill()
    with suppress(psutil.AccessDenied):
        psutil.wait_procs(family, 10)
    return [[p.pid, born] for p, born in family.items() if p.is_running()]


def recorded(c, run, call, server):
    """Whether Tossup's hook checked this call and it has not ended."""
    with c.transaction() as db:
        return bool(
            db.execute(
                "SELECT 1 FROM calls WHERE session=? AND id=? AND server=?",
                (run, call, server),
            ).fetchone()
        )


def explain(error):
    """The message in a client's error, which can be an object."""
    if isinstance(error, dict):
        return str(error.get("message") or json.dumps(error))
    return str(error)


def approval(method, details, item):
    """A Codex request for the board, or None if it cannot show what would be allowed."""
    request = dict(method=method, details=details)
    if item:
        # The rest differs each time the agent asks for the same thing.
        changing = "id type status processId startedAtMs completedAtMs durationMs"
        request["item"] = {k: v for k, v in item.items() if k not in changing.split()}
    item = item or {}
    if method == "item/fileChange/requestApproval":
        if not item.get("changes"):
            return None
        if details.get("grantRoot"):
            request["lasts"] = "Until this session ends"
    elif method == "item/commandExecution/requestApproval":
        # Codex does not say what it would type into a running command.
        if details.get("kind") == "writeStdin" or not (
            details.get("command")
            or details.get("networkApprovalContext")
            or item.get("command")
        ):
            return None
    elif method == "item/permissions/requestApproval":
        request["lasts"] = "Until this turn ends"
    return request


class Factory:
    def __init__(self, board, settings):
        self.board = board
        self.settings = settings
        self.active = set()
        self.cancelled = set()
        self.paused = True
        self.lock = threading.Lock()
        self.closing = threading.Lock()

    def pump(self):
        with self.lock:  # Pausing or quitting now waits until the task counts as active.
            if self.paused or not (task := self.board.take(self.settings)):
                return
            self.active.add(task["run"])
        threading.Thread(target=self.work, args=(task,), daemon=True).start()

    def pause(self):
        """Start nothing more. Return whether a worker is still running."""
        with self.lock:
            self.paused = True
            return bool(self.active)

    def stop(self, task, run=None):
        with self.lock:
            with self.board.c.transaction() as db:
                current = self.board.get(db, task, ["Working"])["run"]
            if run is not None and run != current:
                raise Refused("The task has changed. Reopen it to continue.")
            run = current
            if active := run in self.active:
                self.cancelled.add(run)
        if not active:  # Tossup restarted, or an earlier attempt failed.
            self.close(run)
            error = self.release(run, stopped=True)
            self.board.end(run, error, stopped=True)
            return
        try:
            self.close(run)
        finally:
            with self.board.c.transaction() as db:
                db.execute(
                    "UPDATE permissions SET decision='deny',reason='Stopped' WHERE run=? AND decision IS NULL",
                    (run,),
                )

    def close(self, run):
        """Stop a run's client. Anything that survives stays on record for the next attempt."""
        with self.closing:
            with self.board.c.transaction() as db:
                row = db.execute(
                    "SELECT client FROM tasks WHERE run=?", (run,)
                ).fetchone()
            known = json.loads(row["client"] or "[]") if row else []
            left = kill(known, self.board.c.apps.values())
            with self.board.c.transaction() as db:
                db.execute(
                    "UPDATE tasks SET client=? WHERE run=?", (json.dumps(left), run)
                )
        if left:
            pids = ", ".join(str(pid) for pid, _ in left)
            raise Refused(
                f"Could not stop process {pids}. Close it in Task Manager, then stop the agent again"
            )

    def release(self, run, stopped=False):
        """Release what a closed client held, or leave it for recovery. Return any problem."""
        c, problem = self.board.c, ""
        try:
            if any(r["session"] == run for r in c.status()):
                c.release(run)
        except Exception as exc:
            problem = f"Tossup could not release the agent's apps: {exc}"
            if isinstance(exc, Refused):
                problem = f"Release the agent's apps in the tray. Tossup could not: {exc}"
                c.abandon(run, stopped)
                # The board says which apps need recovery. Others were refused by the app.
                if not any(
                    r["session"] == run and r["phase"] == "owned" and not r["active"]
                    for r in c.status()
                ):
                    problem = ""
        return problem

    def work(self, t):
        error = ""
        run = t["run"]
        tree = None
        try:
            tree = self.board.prepare(t)
            started = time.time()
            cfg = self.settings["models"][t["model"]]
            agent = cfg["agent"]
            with self.board.c.transaction() as db:
                history = [
                    r[0]
                    for r in db.execute(
                        "SELECT body FROM history WHERE task=? AND author IN ('operator','worker') ORDER BY id",
                        (t["id"],),
                    )
                ]
            prompt = (
                "Work only on the task branch. Use Tossup for reservations. Commit, release and call task_finish for review, or task_ask and stop. Never merge or push.\n"
                + "\n".join([t["title"], t["brief"], *history])
            )
            if t.get("restarted"):
                prompt += "\nEarlier work on this task may already be on this branch. Claim any files it changed that need a claim again."
            path = (tree / self.settings.get("factory_prompt", "")).resolve()
            if not path.is_relative_to(tree.resolve()):
                raise Refused("factory_prompt must be inside the worktree")
            if path.is_file():  # Relative to the worktree, so each project has its own.
                prompt = path.read_text("utf8") + "\n" + prompt
            env = dict(
                os.environ,
                TOSSUP_ROOT=str(tree),
                TOSSUP_SESSION=run,
                TOSSUP_HOME=str(Path(self.board.c.database).parent),
            )
            flags = connections(self.settings, agent, env["TOSSUP_HOME"])
            shared = ["tossup", *self.settings.get("native", {})]
            if agent == "claude":
                args = [
                    cfg.get("exe", "claude"),
                    "-p",
                    "--strict-mcp-config",
                    *flags,
                    "--output-format",
                    "stream-json",
                    "--verbose",
                    # Reservations guard these servers. Anything auto mode declines asks the board.
                    "--permission-mode",
                    "auto",
                    "--permission-prompt-tool",
                    "mcp__tossup__approve",
                    "--allowedTools",
                    ",".join(
                        "mcp__" + re.sub(r"[^a-zA-Z0-9_-]", "_", name)
                        for name in shared
                    ),
                    "--disallowedTools",
                    "mcp__tossup__approve",
                ]
                for flag, value in [
                    ("--resume", t["conversation"]),
                    ("--model", cfg.get("model")),
                    ("--effort", cfg.get("effort")),
                ]:
                    if value:
                        args.extend([flag, value])
            elif agent == "codex":
                args = [cfg.get("exe", "codex"), "app-server"]
                args.extend(flags)
                for name in shared:
                    key = f"mcp_servers.{name}.default_tools_approval_mode"
                    # Tossup answers these prompts itself, once its hook has checked the call.
                    mode = "approve" if name == "tossup" else "prompt"
                    args.extend(["-c", f"{key}={toml(mode)}"])
            elif agent == "antigravity":
                args = [cfg.get("exe", "agy"), "acp", *flags]
            else:
                raise Refused(
                    f'Tossup cannot run "{agent}". Correct this model in settings.json'
                )
            with (Path(env["TOSSUP_HOME"]) / f"worker-{t['id']}.log").open("a") as log:
                if run in self.cancelled:
                    raise Refused("Stopped")
                try:
                    p = subprocess.Popen(
                        args,
                        env=env,
                        cwd=tree,
                        stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE,
                        stderr=log,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                        text=True,
                        encoding="utf8",
                        errors="replace",
                    )
                except FileNotFoundError:
                    raise Refused(
                        f"Could not find {args[0]}. Install it, or correct exe for this model in settings.json"
                    ) from None
                try:
                    born = psutil.Process(p.pid).create_time()
                    self.update(t, client=json.dumps([[p.pid, born]]))
                except psutil.NoSuchProcess:
                    pass
                except Exception:  # Nothing could find it later.
                    p.kill()
                    raise
                if run in self.cancelled:
                    raise Refused("Stopped")
                if agent == "codex":
                    self.codex(p, t, cfg, prompt)
                elif agent == "antigravity":
                    from .acp import converse

                    converse(self, p, t, cfg, prompt)
                else:
                    with p.stdin:
                        p.stdin.write(prompt)
                    self.claude(p, t)
                if p.wait(timeout=20):
                    raise Refused(
                        f"The agent's app closed with an error. See worker-{t['id']}.log in the Tossup profile"
                    )
        except Exception as exc:
            error = str(exc)
        try:
            self.close(run)
        except Exception as exc:  # The task stays Working until Stop succeeds.
            self.active.discard(run)
            with self.board.c.transaction() as db:
                self.board.log(db, t["id"], "factory", f"Unstopped {error}\n{exc}")
            return
        if stopped := run in self.cancelled:
            error = ""  # It only says that the client closed.
        error = f"{error}\n{self.release(run, stopped)}".strip()
        if tree is not None:
            for app in self.board.c.apps.values():
                if hasattr(app, "recordings"):
                    try:
                        for video in app.recordings(tree, started):
                            self.board.attach(
                                t["id"], tree, video["video"], video["marks"]
                            )
                    except Exception as exc:
                        error = f"{error}\nCould not attach the recordings: {exc}".strip()
        self.board.end(run, error, stopped)
        self.active.discard(run)
        self.cancelled.discard(run)

    def update(self, t, **values):
        with self.board.c.transaction() as db:
            for k, v in values.items():
                db.execute(f"UPDATE tasks SET {k}=? WHERE run=?", (v, t["run"]))

    def usage(self, agent, windows):
        with self.board.c.transaction() as db:
            for name, (percent, reset, refused) in windows.items():
                if not isinstance(reset, (float, int)):
                    continue
                if not isinstance(percent, (int, float)):
                    percent = None
                if not refused and percent is None:
                    continue
                db.execute(
                    "INSERT OR REPLACE INTO usage_windows VALUES(?,?,?,?,?)",
                    (agent, name, percent, reset, int(refused)),
                )

    def claude_limits(self, info):
        windows = info.get("unifiedWindows") or {
            info.get("rateLimitType") or "current": info
        }
        limits = {}
        for name, w in windows.items():
            if not isinstance(w, dict):
                continue
            used = w.get("utilization")
            limits[name] = (
                round(100 * used, 6) if isinstance(used, (int, float)) else None,
                w.get("resetsAt"),
                not (w.get("status") or "allowed").startswith("allowed"),
            )
        self.usage("claude", limits)

    def codex_limits(self, info):
        limits = {}
        for name in ("primary", "secondary"):
            w = info.get(name)
            if isinstance(w, dict):
                limits[name] = (
                    w.get("usedPercent"),
                    w.get("resetsAt"),
                    bool(info.get("rateLimitReachedType")),
                )
        self.usage("codex", limits)

    def claude(self, p, t):
        complete = False
        for line in p.stdout:
            e = json.loads(line)
            if e.get("session_id"):
                self.update(t, conversation=e["session_id"])
            if e.get("type") == "rate_limit_event":
                self.claude_limits(e.get("rate_limit_info") or {})
            if e.get("type") == "assistant":
                texts = [
                    block["text"]
                    for block in e["message"]["content"]
                    if block.get("type") == "text"
                ]
                if texts:
                    with self.board.c.transaction() as db:
                        self.board.log(db, t["id"], "assistant", "\n".join(texts))
            if e.get("type") == "result":
                if e.get("is_error"):
                    raise Refused(e.get("result") or "Claude reported an error")
                complete = True
        if not complete:
            raise Refused("The agent's app closed before it finished")

    def checked(self, run, items, thread, server, meta):
        """Codex runs a call even if its hook fails. Its prompt does not say which call it is
        for, so each checked call answers one prompt."""
        wanted = (thread, server, meta.get("tool_name"))
        for key, item in items.items():
            if (key[0], item.get("server"), item.get("tool")) == wanted and recorded(
                self.board.c, run, key[1], server
            ):
                del items[key]
                return
        raise Refused("Codex did not run Tossup's hooks. Update it and try again")

    def codex(self, p, t, cfg, prompt):
        step = 1  # Each of the four requests waits for the reply to the one before.
        thread = turn = None
        items = {}

        def send(**message):
            print(json.dumps(message), file=p.stdin, flush=True)

        send(
            id=1,
            method="initialize",
            params=dict(
                clientInfo=dict(name="tossup", version="1"),
                capabilities=dict(experimentalApi=True),
            ),
        )
        for line in p.stdout:
            event = json.loads(line)
            method = event.get("method")
            data = event.get("params", {})
            i = event.get("id")
            if not method:
                if i != step:  # Such as a turn that no longer takes messages.
                    continue
                step += 1
                if "error" in event:
                    raise Refused(explain(event["error"]))
                result = event["result"]
                if i == 1:
                    send(method="initialized")
                    send(id=2, method="hooks/list", params=dict(cwds=[t["tree"]]))
                if i == 2:
                    home = Path(self.board.c.database).parent
                    expected = hooks("codex", self.settings, home)
                    needed = {
                        (name, group["matcher"], group["hooks"][0]["command"])
                        for name, event in (
                            ("preToolUse", "PreToolUse"),
                            ("postToolUse", "PostToolUse"),
                        )
                        for group in expected[event]
                    }
                    trusted = {
                        (h.get("eventName"), h.get("matcher"), h.get("command"))
                        for row in result["data"]
                        for h in row["hooks"]
                        if h.get("enabled")
                        and h.get("trustStatus") in ("trusted", "managed")
                        and not h.get("async")
                    }
                    if not needed <= trusted:
                        raise Refused(
                            "Review the Tossup hooks under /hooks before unattended use"
                        )
                    params = dict(
                        cwd=t["tree"],
                        sandbox="workspace-write",
                        approvalPolicy="on-request",
                        approvalsReviewer="user",
                        model=cfg.get("model"),
                    )
                    if t["conversation"]:
                        params["threadId"] = t["conversation"]
                    send(
                        id=3,
                        method="thread/resume" if t["conversation"] else "thread/start",
                        params=params,
                    )
                if i == 3:
                    thread = result["thread"]["id"]
                    self.update(t, conversation=thread)
                    send(
                        id=4,
                        method="turn/start",
                        params=dict(
                            threadId=thread,
                            input=[dict(type="text", text=prompt)],
                            # Committing in a linked worktree writes to both Git folders.
                            sandboxPolicy=dict(
                                type="workspaceWrite",
                                writableRoots=[
                                    git(t["tree"], *COMMON),
                                    git(t["tree"], "rev-parse", "--absolute-git-dir"),
                                ],
                                networkAccess=False,
                            ),
                            effort=cfg.get("effort"),
                        ),
                    )
                if i == 4:
                    turn = result["turn"]["id"]
            elif i is not None:
                if method != "mcpServer/elicitation/request" and not method.endswith(
                    "/requestApproval"
                ):
                    send(id=i, error=dict(code=-32601, message="Unsupported request"))
                    continue
                item = items.get((data.get("threadId"), data.get("itemId")))
                meta = data.get("_meta") or {}
                server = data.get("serverName")
                if (
                    meta.get("codex_approval_kind") == "mcp_tool_call"
                    and server in self.board.c.servers
                ):
                    self.checked(t["run"], items, data["threadId"], server, meta)
                    decision, reason = "allow", ""
                elif request := approval(method, data, item):
                    decision, reason = self.board.ask(t["run"], request)
                else:
                    decision = "deny"
                    reason = "Tossup cannot show the operator what this would do"
                allow = decision == "allow"
                if not allow and reason:
                    # A denial has no room for a reason. Sent first, they arrive together.
                    text = f"Your request was denied: {reason}"
                    send(
                        id="denied",
                        method="turn/steer",
                        params=dict(
                            threadId=data.get("threadId") or thread,
                            expectedTurnId=data.get("turnId") or turn,
                            input=[dict(type="text", text=text)],
                        ),
                    )
                if method == "mcpServer/elicitation/request":
                    reply = dict(action="accept" if allow else "decline", content={})
                elif method == "item/permissions/requestApproval":
                    reply = dict(
                        permissions=data["permissions"] if allow else {}, scope="turn"
                    )
                else:
                    reply = dict(decision="accept" if allow else "decline")
                send(id=i, result=reply)
            elif method == "item/started":
                items[data["threadId"], data["item"]["id"]] = data["item"]
            elif method == "item/fileChange/patchUpdated":
                if item := items.get((data["threadId"], data["itemId"])):
                    item["changes"] = data["changes"]
            elif method == "item/completed":
                items.pop((data["threadId"], data["item"]["id"]), None)
                if data["item"].get("type") == "agentMessage":
                    with self.board.c.transaction() as db:
                        self.board.log(db, t["id"], "assistant", data["item"]["text"])
            elif method == "account/rateLimits/updated":
                self.codex_limits(data.get("rateLimits") or {})
            elif method == "turn/completed":
                if (data["threadId"], data["turn"]["id"]) != (thread, turn):
                    continue  # A subagent has its own thread.
                if data["turn"]["status"] != "completed":
                    failure = data["turn"].get("error")
                    raise Refused(
                        explain(failure)
                        if failure
                        else f"Codex ended its turn early: {data['turn']['status']}"
                    )
                p.stdin.close()
                return
        raise Refused("The agent's app closed before it finished")
