# Setup

[Install](#install) · [Share Blender](#share-blender) · [Other apps](#other-apps) · [Take turns](#take-turns) · [Connect your agents](#connect-your-agents) · [Add a project](#add-a-project) · [Factory](#factory) · [When an app is stuck](#when-an-app-is-stuck) · [Development](#development)

## Install

You need Windows, Python 3.12 or later, and Git.

```powershell
git clone https://github.com/abreen/Tossup.git
cd Tossup
powershell -ExecutionPolicy Bypass -File .\setup.ps1
```

Open Tossup from the Start menu. It lives in the tray. It runs from this clone, which also holds its integrations, so keep the folder and its `.venv` in place.

Your settings are in `.tossup\settings.json` in your user folder. Quit and reopen Tossup after editing them.

The commands below use:

```powershell
$tool = (Resolve-Path .\.venv\Scripts\tossup.exe).Path
```

`& $tool check` tests the setup. To start with Windows, run `.\startup.ps1`. `.\startup.ps1 -Remove` undoes it. For a trial with separate settings, set `TOSSUP_HOME` to another folder.

## Share Blender

These examples use a game studio called Acme. Tossup is in `C:\Acme\tossup` and the game is in `C:\Acme\game`. Change the paths to yours.

1. In Blender 5.1 or later, open **Preferences > Get Extensions > Repositories** and add `https://lab.blender.org/`. Install and enable the [MCP add-on](https://www.blender.org/lab/mcp-server/). Leave **Auto Start** on.
2. Install the Blender MCP server, from this folder:

   ```powershell
   .\.venv\Scripts\pip install "git+https://projects.blender.org/lab/blender_mcp.git#subdirectory=mcp"
   ```

3. Put this in `settings.json`:

   ```json
   {
     "servers": {"blender": "blender"},
     "native": {
       "blender": {"command": "C:/Acme/tossup/.venv/Scripts/blender-mcp.exe"}
     },
     "apps": {
       "blender": {
         "module": "C:/Acme/tossup/integrations/blender.py",
         "class": "Blender",
         "options": {"exe": "C:/Program Files/Blender Foundation/Blender 5.3/blender.exe"}
       }
     }
   }
   ```

4. Close Blender, run `& $tool check`, and reopen Tossup. Then [connect your agents](#connect-your-agents).

Tossup now opens the right scene for each agent and saves it before the next one. [More about Blender](spec/blender.md).

- `servers` maps each MCP server to the app it controls. Two servers for one app share an app name.
- `native` is how to start the server. Factory workers need it. Leave it out if your client already has the server and you don't use the factory, or it is registered twice.
- `apps` is the integration that opens, saves and closes the app. It is optional.

## Other apps

Any app with an MCP server works. Only Blender has an integration so far, so with the others you or the agent open and save the app.

| App | MCP server |
| --- | --- |
| Godot | [godot-mcp](https://github.com/Coding-Solo/godot-mcp) |
| Inkscape | [inkscape_mcp](https://github.com/aravindev/inkscape_mcp) |
| Minecraft: Java Edition | [minecraft-mcp-server](https://github.com/yuniko-software/minecraft-mcp-server) |

These are separate projects, and we haven't tested them with Tossup. Install one by its own instructions, then add it next to Blender:

```json
{
  "servers": {
    "blender": "blender",
    "godot": "godot",
    "inkscape": "inkscape",
    "minecraft": "minecraft"
  },
  "native": {
    "blender": {"command": "C:/Acme/tossup/.venv/Scripts/blender-mcp.exe"},
    "godot": {
      "command": "cmd",
      "args": ["/c", "npx", "@coding-solo/godot-mcp"],
      "env": {"GODOT_PATH": "C:/Acme/tools/godot.exe"}
    },
    "inkscape": {"command": "uvx", "args": ["inkscape_mcp"]},
    "minecraft": {
      "command": "cmd",
      "args": ["/c", "npx", "-y", "github:yuniko-software/minecraft-mcp-server", "--host", "localhost", "--port", "25565", "--username", "AcmeBot"]
    }
  }
}
```

Keep the `apps` part from the Blender example. To have Tossup open and save another app too, [write an integration](INTEGRATIONS.md).

## Take turns

Agents use three Tossup tools:

| Tool | What it does |
| --- | --- |
| `acquire` | Reserve, such as `{"targets": {"blender": "art/tree.blend"}}`. For an app without an integration, use `""`. List everything needed in one request. A null target keeps an app quiet without using it. |
| `wait` | Keep waiting in the queue |
| `release` | Hand over, or leave the queue. An integration saves first. |

Ending a session also releases its apps, except in Antigravity. To use an app yourself, choose **Reservations > Reserve** in the tray. You wait in the same queue.

Tossup shows a Windows notification when an app changes hands or needs you, and when tasks or the factory change. To mute them, open **System > Notifications** in Windows Settings. They are listed there as Python.

## Connect your agents

Repeat this whenever `servers` or `native` changes, and after updating Tossup. To update, quit Tossup, pull, and run `setup.ps1` again. Replace the old Tossup hooks instead of keeping both, or every app call is refused. These commands print the entries to add and change nothing:

```powershell
& $tool preview claude
```

```powershell
& $tool preview codex
```

```powershell
& $tool preview antigravity
```

| Client | Merge into |
| --- | --- |
| Claude Code | `hooks` into `~/.claude/settings.json`, `mcpServers` into `~/.claude.json` |
| Codex | everything into `~/.codex/config.toml`, then trust the hooks under `/hooks` |
| Antigravity | each part into the file it names, in `~/.gemini/config` |

1. Remove any other `tossup` entry from project configuration, including existing worktrees. It can take precedence.
2. Restart open sessions. After an update, also quit and reopen Tossup.
3. Try each client on something harmless first. A disabled or untrusted hook protects nothing.

Tested with Claude Code 2.1.334, Codex 0.179 and Antigravity CLI 1.6.4. Tossup's hooks also run in the Antigravity app. Its IDE is untested.

## Add a project

Choose **Projects > Register** in the tray, or:

```powershell
& $tool register Acme C:\Acme\game .blend .png
```

The folder is the main checkout, on the branch you merge into. The extensions are optional. Files with them can be changed in only one worktree at a time, and agents claim them with `checkout`. A claim ends when the file matches the main branch again or its worktree is deleted.

To block commits of unclaimed files, run `tossup staged` from a Git pre-commit hook. Setup installs no hooks.

`& $tool archive Acme` and `& $tool restore Acme` pause and resume a project.

## Factory

Experimental. Workers have been tested with scripted model replies, not real tasks. Start with one, on a project you can afford to lose.

**Resuming the factory with an enabled model can spend money.** It starts paused each time Tossup opens.

Workers run the client's own command-line app with your sign-in, so their work counts against your plan. If the client uses an API key, you pay API prices. Claude Code does that whenever `ANTHROPIC_API_KEY` is set.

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
- **Discard** removes the worktree and the task with its history, and keeps the branch. It refuses uncommitted files and asks before deleting ignored ones.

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
