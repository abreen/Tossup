# Setup

[Install](#install) · [Share an app](#share-an-app) · [Connect your agents](#connect-your-agents) · [Add a project](#add-a-project) · [Factory](#factory) · [When an app is stuck](#when-an-app-is-stuck) · [Development](#development)

## Install

You need Windows, Python 3.12 or later, and Git. From this folder:

```powershell
powershell -ExecutionPolicy Bypass -File .\setup.ps1
```

Open Tossup from the Start menu. It lives in the tray. Keep this folder and its `.venv` in place.

Your settings are in `.tossup\settings.json` in your user folder. Quit and reopen Tossup after editing them.

The commands below use:

```powershell
$tool = (Resolve-Path .\.venv\Scripts\tossup.exe).Path
```

`& $tool check` tests the setup. To start with Windows, run `.\startup.ps1`. `.\startup.ps1 -Remove` undoes it. For a trial with separate settings, set `TOSSUP_HOME` to another folder.

## Share an app

In `settings.json`, map the app's MCP server name to a resource name:

```json
{
  "servers": {"device-server": "device"},
  "native": {"device-server": {"command": "example-server", "args": []}}
}
```

- `servers` is required. Two servers for one app share a resource name.
- `native` is how to start the server. Factory workers need it. Leave it out if your client already has the server and you don't use the factory, or it is registered twice.
- `apps` is optional. It lets Tossup open, save and close the app at each handoff. Without it, whoever has the app does that. No Godot or Blender integration is included. See [Integrations](INTEGRATIONS.md).

Agents then use three Tossup tools:

| Tool | What it does |
| --- | --- |
| `acquire` | Reserve, such as `{"targets": {"device": ""}}`. List everything needed in one request. A null target keeps an app quiet without using it. |
| `wait` | Keep waiting in the queue |
| `release` | Hand over, or leave the queue. An integration saves first. |

Ending a session also releases its apps. To use an app yourself, choose **Reservations > Reserve** in the tray. You wait in the same queue.

## Connect your agents

Repeat this whenever `servers` or `native` changes. These commands print the entries to add and change nothing:

```powershell
& $tool preview claude
```

```powershell
& $tool preview codex
```

| Client | Merge into |
| --- | --- |
| Claude Code | `hooks` into `~/.claude/settings.json`, `mcpServers` into `~/.claude.json` |
| Codex | everything into `~/.codex/config.toml`, then trust the hooks under `/hooks` |

1. Remove any other `tossup` entry from project configuration, including existing worktrees. It can take precedence.
2. Restart open sessions.
3. Try each client on something harmless first. A disabled or untrusted hook protects nothing.

Tested with Claude Code 2.1.334 and Codex 0.179.

Antigravity cannot reserve an app. Its PreToolUse hook can run the same `tossup hook` command to keep it out of shared ones. Experimental.

## Add a project

Choose **Projects > Register** in the tray, or:

```powershell
& $tool register NAME PATH .tscn .blend
```

`PATH` is the main checkout, on the branch you merge into. The extensions are optional. Files with them can be changed in only one worktree at a time, and agents claim them with `checkout`. A claim ends when the file matches the main branch again or its worktree is deleted.

To block commits of unclaimed files, run `tossup staged` from a Git pre-commit hook. Setup installs no hooks.

`archive NAME` and `restore NAME` pause and resume a project.

## Factory

Experimental. Workers have been tested with scripted model replies, not real tasks. Start with one, on a project you can afford to lose.

**Resuming the factory with an enabled model can spend money.** It starts paused each time Tossup opens.

```json
{
  "running": 1,
  "pool": 2,
  "usage": 90,
  "default_model": "codex",
  "models": {
    "codex": {"agent": "codex", "model": "MODEL_ID", "effort": "medium", "enabled": true}
  }
}
```

| Setting | Meaning |
| --- | --- |
| `running` | Workers at once |
| `pool` | Worktrees per project |
| `usage` | Stop starting work at this percent of a usage window |
| `factory_prompt` | Optional instruction file inside each worktree |

- Only you can queue a task. Agents can add drafts to the Backlog.
- Workers edit, commit and use shared apps without asking. They ask on the board for anything their client declines.
- **Merge** fast-forwards the main checkout to the commit you reviewed. If the branches have diverged, send the task back.
- **Discard** removes the worktree and keeps the branch. It refuses uncommitted files and asks before deleting ignored ones.

On the board, drag cards to order them. On a touch screen, press and hold first. With the keyboard, use Alt and an arrow key. The board is only reachable from this computer. Its key changes each time Tossup starts, so open it from the tray.

## When an app is stuck

An interrupted call may still be running, so Tossup keeps the app reserved. The tray's **Status** says when this happens.

1. Look at the app. Wait for it to finish, and save your work.
2. In the tray, open **Reservations**, pick the session and choose **Recover**.

Recover only clears the reservation. It does not check or save anything. For a session that crashed while waiting, choose **Cancel**.

If a call is refused because the client sent no turn ID, send a message in that session and try again. Claude has none until your first message after starting or resuming. An older client may need an update.

## Development

```powershell
.\.venv\Scripts\pip install -e .[test]
```

```powershell
.\.venv\Scripts\playwright install chromium
```

```powershell
.\.venv\Scripts\python -m pytest tests
```

The board is TypeScript in `web/`, built into `tossup/board.html`. To change it, install [Bun](https://bun.sh) and run `bun install --cwd web` once. Then run `bun web/build.ts` and `bun test web`.
