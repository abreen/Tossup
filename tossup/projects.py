"""Project membership comes from Git. Asset ownership survives application handoff."""

import json
import os
import subprocess
from pathlib import Path

from .core import Refused


def git(root, *args):
    result = subprocess.run(
        ["git", "-C", root, *args],
        capture_output=True,
        encoding="utf8",
        timeout=1800,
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


def trees(root):
    return [
        Path(item[9:]).resolve()
        for item in git(root, "worktree", "list", "--porcelain", "-z").split("\0")
        if item.startswith("worktree ")
    ]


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
        with self.c.transaction() as db:
            p = db.execute("SELECT * FROM projects WHERE name=?", (name,)).fetchone()
            if not p:
                raise Refused("Unknown project")
            if archived:
                checkouts = trees(p["root"])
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
        extensions = tuple(json.loads(p["extensions"]))

        def matches(name):
            return name.lower().endswith(extensions)

        def changed(tree):
            base = git(tree, "merge-base", main, "HEAD")
            files = set()
            for args in [
                ("diff", base, "--name-only", "--no-renames", "-z"),
                ("diff", "--cached", base, "--name-only", "--no-renames", "-z"),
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
        with self.c.transaction() as db:
            checkouts = trees(root)
            identities = {t: generation(t) for t in checkouts}
            changes = {t: changed(t) for t in checkouts}
            for row in db.execute(
                "SELECT * FROM assets WHERE project=?", (project,)
            ).fetchall():
                tree = Path(row["owner"])
                if tree not in changes:
                    continue
                if row["generation"] != identities[tree]:
                    raise Refused(
                        f"Asset owner changed or is unverified: {tree}. Reconcile the claim before continuing"
                    )
                key = (project, row["file"])
                if row["file"].lower() in changes[tree]:
                    db.execute(
                        "UPDATE assets SET used=1 WHERE project=? AND file=?", key
                    )
                elif row["base"] is None:
                    # Offline snapshot. Keep the claim until the owner explicitly releases it.
                    continue
                elif row["used"] or row["base"] != git(
                    root, "ls-tree", main, "--", row["file"]
                ):
                    db.execute("DELETE FROM assets WHERE project=? AND file=?", key)

            def claims():
                return {
                    r["file"].lower(): r["owner"]
                    for r in db.execute(
                        "SELECT * FROM assets WHERE project=?", (project,)
                    )
                }

            held = claims()
            if action == "staged":
                files = {
                    n
                    for n in git(
                        root,
                        "diff",
                        "--cached",
                        "--name-only",
                        "--no-renames",
                        "-z",
                    ).split("\0")
                    if matches(n)
                }
            if action == "merge":
                files = changes[root]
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
                            git(root, "ls-tree", main, "--", file),
                            identities[root],
                        ),
                    )
                elif not owner or Path(owner) != root:
                    raise Refused(f"Claim {file} here first")
                elif action == "release" and file.lower() not in changes[root]:
                    db.execute(
                        "DELETE FROM assets WHERE project=? AND file=?", (project, file)
                    )
            if any(generation(t) != identity for t, identity in identities.items()):
                raise Refused("Worktree changed during asset check")
            return claims()


def asset_tools(api, c, root):
    projects = Projects(c)

    @api.tool()
    def checkout(paths: list[str]) -> dict:
        """Claim files or folders as one batch for this worktree."""
        return projects.assets(root, "claim", paths)

    @api.tool()
    def release_assets(paths: list[str]) -> dict:
        """Return unchanged claims. Changes stay claimed until integrated or undone."""
        return projects.assets(root, "release", paths)

    @api.tool()
    def claims() -> dict:
        return projects.assets(root, "list")
