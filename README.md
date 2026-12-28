# Tossup

```text
█████████████╗
███████████████╗
╚═════███████████╗
      █████╔═██████╗
      █████║ ╚═██████╗
      █████║   ╚═════╝
      █████║
      █████║
      █████║
      ╚════╝
```

Tossup coordinates local applications across Git worktrees. A SQLite file in one operator profile holds reservations, unfinished calls, projects, asset claims, worker approvals and the board. Each client talks directly to the application's MCP server. The desktop provides the tray, browser board and factory. Interactive reservations also work when the desktop is closed.

> **Early release, Windows only.** Sharing applications between Claude Code and Codex sessions is the tested part. Factory workers and Antigravity support are experimental. Settings and behavior may still change.

## Windows quick start

Use Python 3.12 or later and Git. Run this once in PowerShell from this checkout.

```powershell
powershell -ExecutionPolicy Bypass -File .\setup.ps1
```

Then open Tossup from the Start menu, now and after quitting it. Setup adds that entry and creates a profile in `.tossup` in your user folder, with an empty `settings.json`. It keeps an existing profile. Quit and reopen Tossup after editing the settings.

Commands below use `$tool = (Resolve-Path .\.venv\Scripts\tossup.exe).Path`. `& $tool` alone opens the app and `& $tool check` tests the setup. Set `TOSSUP_HOME` only to use a different profile, such as for a trial.

Choose **Open board** in the tray and select a project if more than one is registered. **New task** adds work to Backlog or straight to the queue. To schedule a Backlog task, open its card and choose **Add to queue**, or drag it to the right edge: the queue opens there and takes the card where you drop it. Type a name under **New section** below the cards to divide the Backlog, then drag cards under it. The **Queue** button shows what is running and what comes next. Drag within the queue or Backlog to reorder, or between them. On a touch screen, press and hold before dragging. With a card focused, Alt and an arrow key reorder it.

**Needs you** appears above the cards while questions, permission requests, reviews or stuck tasks wait for you. Open a task to see its report, attachments and history. Esc, the browser’s Back or a tab returns to the board, and unsaved words stay until you save, send or reload. The packaged board listens on 127.0.0.1 and requires a new key every launch. Reopen it from the tray after restarting Tossup.

Register a primary Git worktree under **Projects** in the tray or use `& $tool register NAME PATH .bin`. The optional extensions select files requiring checkout. Use `archive NAME` and `restore NAME` to pause or resume a project. A claim ends when its file matches the integration branch again or its worktree is deleted. The optional `staged` command checks the staged set from a checkout root and ignores files identical to the integration branch. Setup installs no Git or agent hooks.

The tray shows **Status** with usage windows, application menus supplied by local integrations, and **Factory** controls. Under **Reservations**, choose **Reserve** to enter a request in one form, or select a session to manage its reservation. Open for myself waits in the same queue as agents. Cancel request withdraws a pending request. Release to agents saves and frees just that application. Default model persists in the local profile and leaves account enablement and usage limits unchanged.

To start with Windows, run `.\startup.ps1`. Supply `-Remove` to undo it, or `-ProfilePath` for another profile. The shortcut points to this checkout. Keep the virtual environment in place.

## Clients

Desktop apps and ordinary client sessions need Tossup in the client's own configuration. `& $tool preview claude` and `& $tool preview codex` print the entries and change nothing. For Claude, merge `hooks` into `~/.claude/settings.json` and `mcpServers` into `~/.claude.json`. For Codex, merge the TOML into `~/.codex/config.toml`. User configuration covers every worktree. First remove any other `tossup` entry or guard from project configuration, including existing worktrees, because project entries can take precedence. Restart open sessions afterwards.

Each session is identified by its own client session ID and works in the checkout it is currently in. A tool call that no hook reported is refused. Ending a session saves and releases its reservation. If it closes during a native call, the reservation stays until you check the application and use **Recover** under **Reservations** in the tray. A client that crashes cannot report its end, so use the tray to release or cancel for it.

Trust the Tossup hooks in Codex under `/hooks` before sharing anything. Check both clients against a harmless tool first. Tested with Claude Code 2.1.334 and Codex 0.179. Clients may skip disabled, failed or untrusted hooks. A shared OS account requires cooperative use.

Map the exact MCP server name to a resource under `servers`, such as `"servers":{"device-server":"device"}`. The example assumes an existing server named `device-server`. To supply its command from this profile, add `"native":{"device-server":{"command":"example-server","args":[]}}`. Avoid duplicate registrations. Desktop workers need the native entries supplied explicitly. Tossup allows for clients replacing spaces and punctuation in tool names. Optional `apps` entries open, save and close an application during handoff. [INTEGRATIONS.md](INTEGRATIONS.md) explains how to write one and includes an example. Only use trusted local configuration.

Ask the client to call Tossup's `acquire` with `{"targets":{"device":""}}`, use the native server, then call `release`. Specify multiple targets together. A null target reserves a quiet companion without authorizing native use. For a queue entry call `wait` again or cancel with `release`. Change a resource set by releasing it first. The server keeps queued requests until cancellation. Select a queued session under **Reservations** in the tray to cancel an abandoned request.

Antigravity support is experimental and has only been tested with simulated events. Its PreToolUse hook can run the same `tossup hook` command, which is meant to keep it out of shared applications.

Every admitted call has a completion record. Clients report no completion for some failed or denied calls, so an agent's next Tossup call or the end of its turn settles that turn's earlier ones. Interrupting a turn during a native call leaves the call open, because the application may still be working. So does rejecting a call in Claude in a way that stops the turn. Native calls are refused when the client sends no turn ID, because an interruption could not be tracked. Claude sends none until the first message after it starts or resumes, so send one and try again. An older client may need an update. Release is then refused until you use Recover. The session's next Tossup or application call, or the end of its next turn, makes the tray status show that Recover is needed. An ordinary refusal, such as a failed build or an unsaved document, leaves the reservation as it was. Only an uncertain result blocks reuse. Check the actual process, active commands, document and disk state before using Recover. Save any edits manually first. Recover clears the reservation and operation records. Elapsed time never proves a call finished.

## Factory (experimental)

Workers have been tested with the installed clients and scripted model replies, not yet on real tasks. Start with one worker on a project you can afford to lose, and review everything before merging.

The factory starts paused. Set `running`, per-project `pool`, the reported usage threshold `usage` in percent, `default_model` and `models` in settings. A model entry can look like `"local-choice":{"agent":"codex","model":"MODEL_ID","effort":"medium","enabled":false}`. Enable only authorized accounts. The tray shows each reported usage window separately. When one reaches the threshold or reports a refusal, new work for that provider waits for a lower reading or the reported reset time. Reports without a reset time are ignored. Usage gating depends on client reports and does not guarantee a spending cap. Resuming the factory with enabled models can spend money.

Only an operator adds a task to the queue. Workers use separate Git branches and the same scheduler. Workers may edit, commit and use Tossup and the native servers without approval. Claude workers run in auto mode and Codex workers in its workspace sandbox. Anything else either declines asks the board. `factory_prompt` names an optional instruction file inside each worktree. A worker can leave notes, ask a question, request reconsideration of a denial, or submit committed changes. Resume supplies the operator's answer to the existing conversation. Merge verifies the reviewed tip and fast-forwards the primary checkout. Untracked files there are fine unless the merge would overwrite one. Send diverged work back for integration. Discard removes a task and its worktree and keeps the branch and commits. It refuses uncommitted files, and lists ignored files such as build output for a second confirmation before deleting them. Nothing pushes automatically.

The TypeScript board ships as one self-contained page. To change `web/`, run `bun install --cwd web` once. Afterwards, run `bun web/build.ts` to regenerate `tossup/board.html`, then `bun test web`. The packaged app needs no JavaScript build tools. Tossup is MIT licensed. The page embeds the Inter, Manrope and Accent Mono fonts under the [SIL Open Font License](web/fonts), and OverType under the MIT License.

Use `pip install -e .[test]`, `playwright install chromium` and `python -m pytest tests` inside the virtual environment. `tests/test_page.py` drives the board in a real browser and is skipped without one.
