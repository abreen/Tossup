<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/logo-dark.svg">
  <img src="docs/logo.svg" width="180" alt="Tossup">
</picture>

**Tossup** is a small Windows app that lets multiple agents take turns using a desktop application, or another resource such as a hardware device.

- **Run many agents at once**, across providers and harnesses. Each session waits in a queue for the resource it needs.
- **Reserve a resource for yourself** at any time, such as for playtesting or acceptance testing.
- **Queue tasks for agents** from Claude Code, Codex and Google Antigravity in an experimental software factory. The factory waits its turn through Tossup too. Antigravity can only do work that needs no shared app.

For example, say you're making an open source game. Claude Code is modeling a tree in Blender while Codex builds a level in Godot. A third session also needs Blender, so it waits in line. When the tree is done, Tossup saves the scene and hands Blender over. When you want to playtest, you reserve Godot, and the agents wait for you.

It works with any app that has an MCP server. [Blender](SETUP.md#share-blender) is supported out of the box.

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

Then [share Blender](SETUP.md#share-blender) or [another app](SETUP.md#other-apps), and [connect your agents](SETUP.md#connect-your-agents).

[Setup](SETUP.md) · [Known issues](KNOWN_ISSUES.md) · [Integrations](INTEGRATIONS.md) · [Design](ARCHITECTURE.md) · [Spec](spec)

MIT licensed. The board includes OverType (MIT) and fonts under the [SIL Open Font License](web/fonts).
