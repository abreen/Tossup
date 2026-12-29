"""Project membership comes from Git. Asset ownership survives application handoff."""

import json
import os
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

from .core import Refused


def git(root, *args):
    result = subprocess.run(
        ["git", "-C", root, *args],
        # On Windows, Git freezes on the pipe an MCP server is reading.
        stdin=subprocess.DEVNULL,
        capture_output=True,
        encoding="utf8",
        timeout=1800,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        env={
            k: v
            for k, v in os.environ.items()
            if k
            not in (
                "GIT_DIR",
                "GIT_WORK_TREE",
                "GIT_COMMON_DIR",
                "GIT_INDEX_FILE",
                "GIT_PREFIX",
            )
        },
    )
    if result.returncode:
        raise Refused(result.stderr)
    return result.stdout.rstrip("\n")


def generation(folder):
    info = Path(folder).stat()
    return f"{info.st_dev}-{info.st_ino}"


COMMON = ("rev-parse", "--path-format=absolute", "--git-common-dir")
NAMES = ("--name-only", "--no-renames", "-z")


def trees(root):
    return [
        Path(item[9:]).resolve()
        for item in git(root, "worktree", "list", "--porcelain", "-z").split("\0")
        if item.startswith("worktree ")
    ]


def clean(tree):
    """Whether a worktree has no open edits, whatever the user's Git settings leave out."""
    if git(
        tree,
        "-c",
        "core.fsmonitor=false",
        "status",
        "--porcelain",
        "--ignore-submodules=none",
        "--untracked-files=all",
    ):
        return False
    if hidden := hidden_edits(tree):
        raise Refused(
            f"Git is set to ignore changes to {', '.join(hidden)}. Clear their assume-unchanged or skip-worktree flag with git update-index, then commit or undo the edits"
        )
    return True


def hidden_edits(tree):
    """Files that status skips because of an index flag, and that differ from the index.
    Sparse checkouts flag the files they leave out. Those are absent, not edited."""
    flagged, current = {}, {}
    for line in git(tree, "ls-files", "-v", "--stage", "-z").split("\0"):
        if line and (line[0] == "S" or line[0].islower()):
            info, name = line.split("\t", 1)
            if os.path.lexists(Path(tree) / name):
                flagged[name] = info.split()[2]
    names = [n for n in flagged if (Path(tree) / n).is_file()]
    for start in range(0, len(names), 50):  # Windows limits a command's length.
        batch = names[start : start + 50]
        hashes = git(tree, "hash-object", "--", *batch).split("\n")
        current.update(zip(batch, hashes))
    return [n for n, blob in flagged.items() if current.get(n) != blob]


class Projects:
    def __init__(self, c):
        self.c = c
        with c.transaction() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS projects(name TEXT PRIMARY KEY,root TEXT UNIQUE,branch TEXT,extensions TEXT,archived INTEGER DEFAULT 0)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS assets(project TEXT,file TEXT COLLATE NOCASE,owner TEXT,used INTEGER,base TEXT,generation TEXT,PRIMARY KEY(project,file))"
            )
            if not any(
                r["name"] == "generation"
                for r in db.execute("PRAGMA table_info(assets)")
            ):
                # Old claims cannot be authenticated by observing today's directory.
                db.execute("ALTER TABLE assets ADD COLUMN generation TEXT")

    def register(self, name, root, extensions=()):
        root = Path(root).resolve(strict=True)
        branch = git(root, "branch", "--show-current")
        if not name or not branch or trees(root)[0] != root:
            raise Refused("Select the primary checkout on its integration branch")
        with self.c.transaction() as db:
            db.execute(
                "INSERT INTO projects(name,root,branch,extensions) VALUES(?,?,?,?)",
                (name, str(root), branch, json.dumps(extensions)),
            )

    def list(self):
        with self.c.transaction() as db:
            return [dict(p) for p in db.execute("SELECT * FROM projects")]

    def archive(self, name, archived):
        p = next((p for p in self.list() if p["name"] == name), None)
        if not p:
            raise Refused("Unknown project")
        checkouts = trees(p["root"]) if archived else []
        with self.c.transaction() as db:
            if archived:
                if any(
                    Path(r[0]) in checkouts
                    for r in db.execute("SELECT root FROM requests")
                ):
                    raise Refused("Release project resources first")
                if (
                    db.execute(
                        "SELECT 1 FROM sqlite_master WHERE name='tasks'"
                    ).fetchone()
                    and db.execute(
                        "SELECT 1 FROM tasks WHERE project=? AND stage NOT IN ('Backlog','Done')",
                        (name,),
                    ).fetchone()
                ):
                    raise Refused("Project has pending tasks")
            db.execute(
                "UPDATE projects SET archived=? WHERE name=?", (int(archived), name)
            )

    def find(self, root):
        primary = trees(root)[0]
        for p in self.list():
            if (
                Path(p["root"]) == primary
                and not p["archived"]
                and root in trees(primary)
            ):
                return p
        raise Refused("Register or restore project first")

    def assets(self, root, action, paths=()):
        root = Path(root).resolve()
        if action == "staged" and os.getenv("GIT_INDEX_FILE"):
            index = (root / os.environ["GIT_INDEX_FILE"]).resolve()
            if (
                index
                != Path(
                    git(
                        root,
                        "rev-parse",
                        "--path-format=absolute",
                        "--git-path",
                        "index",
                    )
                ).resolve()
            ):
                raise Refused("Stage files before committing a partial selection")
        p = self.find(root)
        project = p["name"]
        main = p["branch"]
        extensions = tuple(e.lower() for e in json.loads(p["extensions"]))

        def matches(name):
            return name.lower().endswith(extensions)

        def changed(tree):
            base = git(tree, "merge-base", main, "HEAD")
            files = set()
            for args in [
                ("diff", base, *NAMES),
                ("diff", "--cached", base, *NAMES),
                ("ls-files", "--others", "--exclude-standard", "-z"),
            ]:
                files.update(
                    n.lower() for n in git(tree, *args).split("\0") if matches(n)
                )
            return files

        files = set()
        for path in paths:
            for app in self.c.apps.values():
                if hasattr(app, "asset_path"):
                    path = app.asset_path(root, path)
            target = (root / path).resolve()
            target.relative_to(root)
            group = [
                f.relative_to(root).as_posix()
                for f in (target.rglob("*") if target.is_dir() else [target])
                if matches(f.name) and f.resolve().is_relative_to(root)
            ]
            if not group:
                raise Refused(f"No matching files for {path}")
            files.update(group)
        if action == "staged":
            staged, differs = (
                set(git(root, "diff", "--cached", *ref, *NAMES).split("\0"))
                for ref in ([], [main])
            )
            # Main's own version arrives when integrating main. It is not this worktree's edit.
            files = {n for n in staged & differs if matches(n)}
            if not files:
                return {}
        # One asset change at a time. Git can take seconds, so it runs outside the database lock.
        with self.lock():
            checkouts = trees(root)
            identities = {t: generation(t) for t in checkouts}
            with ThreadPoolExecutor(8) as pool:
                changes = dict(zip(checkouts, pool.map(changed, checkouts)))
            tracked = {
                line.split("\t", 1)[1]: line
                for line in git(root, "ls-tree", "-r", "-z", main).split("\0")
                if matches(line)
            }
            if action == "merge":
                files = changes[root]
            if any(generation(t) != identity for t, identity in identities.items()):
                raise Refused("Worktree changed during asset check")
            with self.c.transaction() as db:
                return self.settle(
                    db, project, root, action, files, identities, changes, tracked
                )

    def unclaim(self, name, file):
        """Operator only, after inspecting the worktree. Verified claims end by themselves."""
        p = next((p for p in self.list() if p["name"] == name), None)
        if not p:
            raise Refused("Unknown project")
        file = file.replace("\\", "/")
        with self.lock():
            checkouts = trees(p["root"])
            with self.c.transaction() as db:
                row = db.execute(
                    "SELECT owner,generation FROM assets WHERE project=? AND file=?",
                    (name, file),
                ).fetchone()
                if not row:
                    raise Refused(f"No claim on {file}")
                if row["generation"] in [
                    generation(t)
                    for t in (*checkouts, Path(row["owner"]))
                    if t.exists()
                ]:
                    raise Refused(
                        f"This claim is verified. Release it from its worktree: {row['owner']}"
                    )
                db.execute(
                    "DELETE FROM assets WHERE project=? AND file=?", (name, file)
                )

    @contextmanager
    def lock(self):
        db = sqlite3.connect(str(self.c.database) + ".assets", timeout=600)
        try:
            with db:
                db.execute("BEGIN IMMEDIATE")
                yield
        finally:
            db.close()

    def settle(self, db, project, root, action, files, identities, changes, tracked):
        """Update claims from what Git reported, then apply one action."""

        def object_id(line):
            return line.split("\t")[0]

        for row in db.execute(
            "SELECT * FROM assets WHERE project=?", (project,)
        ).fetchall():
            tree = Path(row["owner"])
            if tree not in changes:
                same = [t for t, i in identities.items() if i == row["generation"]]
                if same:  # Git moved the worktree. Its claims follow.
                    tree = same[0]
                    db.execute(
                        "UPDATE assets SET owner=? WHERE project=? AND file=?",
                        (str(tree), project, row["file"]),
                    )
                elif not tree.exists():  # Deleted outside Tossup, with its files.
                    db.execute(
                        "DELETE FROM assets WHERE project=? AND file=?",
                        (project, row["file"]),
                    )
            if tree not in changes:
                continue
            if row["generation"] != identities[tree]:
                raise Refused(
                    f"Asset owner changed or is unverified: {tree}. Ask the operator to inspect that worktree, then run: & \"{Path(sys.executable).with_name('tossup.exe')}\" unclaim \"{project}\" \"{row['file']}\""
                )
            key = (project, row["file"])
            if row["file"].lower() in changes[tree]:
                db.execute("UPDATE assets SET used=1 WHERE project=? AND file=?", key)
            elif row["base"] is None:
                # Offline snapshot. Keep the claim until the owner explicitly releases it.
                continue
            elif row["used"] or object_id(row["base"]) != object_id(
                tracked.get(row["file"], "")
            ):
                db.execute("DELETE FROM assets WHERE project=? AND file=?", key)

        def claims():
            return {
                r["file"].lower(): r["owner"]
                for r in db.execute("SELECT * FROM assets WHERE project=?", (project,))
            }

        # Checked here, so a claim is either seen by a reuse or Discard, or refused.
        if action == "claim" and any(
            Path(r[0]) == root
            for r in db.execute("SELECT root FROM requests WHERE phase='switching'")
        ):
            raise Refused("This worktree is being reused or discarded")
        held = claims()
        for file in files:
            owner = held.get(file.lower())
            if action == "claim":
                if (owner and Path(owner) != root) or any(
                    t != root and file.lower() in changes[t] for t in changes
                ):
                    raise Refused(f"{file} is held or changed elsewhere")
                db.execute(
                    "INSERT OR IGNORE INTO assets VALUES(?,?,?,?,?,?)",
                    (
                        project,
                        file,
                        str(root),
                        int(file.lower() in changes[root]),
                        tracked.get(file, ""),
                        identities[root],
                    ),
                )
            elif not owner or Path(owner) != root:
                raise Refused(f"Claim {file} here first")
            elif action == "release" and file.lower() not in changes[root]:
                db.execute(
                    "DELETE FROM assets WHERE project=? AND file=?", (project, file)
                )
        return claims()


def asset_tools(api, c, who):
    projects = Projects(c)

    @api.tool()
    def checkout(paths: list[str]) -> dict:
        """Claim files or folders as one batch for this worktree, before changing or creating them."""
        return projects.assets(who()[1], "claim", paths)

    @api.tool()
    def release_assets(paths: list[str]) -> dict:
        """Return unchanged claims. Changes stay claimed until integrated or undone."""
        return projects.assets(who()[1], "release", paths)

    @api.tool()
    def claims() -> dict:
        """Every claimed file in this project and the worktree that has it."""
        return projects.assets(who()[1], "list")
