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

**Many coding agents. One Godot or Blender. Tossup makes them take turns.**

Works with Claude Code and Codex, and any app that has an MCP server.

> Early release. Windows only.

## See who has what

![The tray menu lists which session owns each app and which is waiting](docs/tray.png)

One owner at a time. Everyone else waits in line. No handoff while a call is unfinished.

## Hand out work

![The board shows tasks that need you, the backlog and the queue](docs/board.png)

Drag a task to the queue. An agent does it in its own Git worktree. Experimental.

## Decide what lands

Read the report. Merge it or send it back. Nothing is pushed.

## Install

With Python 3.12 or later and Git, from this folder:

```powershell
powershell -ExecutionPolicy Bypass -File .\setup.ps1
```

Then [share an app](SETUP.md#share-an-app) and [connect your agents](SETUP.md#connect-your-agents).

[Setup](SETUP.md) · [Known issues](KNOWN_ISSUES.md) · [Integrations](INTEGRATIONS.md) · [Design](ARCHITECTURE.md) · [Spec](spec)

MIT licensed. The board includes OverType (MIT) and fonts under the [SIL Open Font License](web/fonts).
