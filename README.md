<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/logo-dark.svg">
  <img src="docs/logo.svg" width="180" alt="Tossup">
</picture>

**Tossup** is a small Windows app that lets multiple agents take turns using a desktop application, or another resource such as a hardware device.

- **Run many agents at once**, across providers and harnesses. Each session waits in a queue for the resource it needs.
- **Reserve a resource for yourself** at any time, such as for playtesting or acceptance testing.
- **Queue tasks for agents** from Claude Code, Codex and Google Antigravity in an experimental software factory. The factory waits its turn through Tossup too.
- **Use the plan you already pay for.** The factory runs each agent's own command-line app headless, not the API, so signed in with a plan you avoid API prices, unless that app is set to use an API key.
- **Stay within your limits.** The factory caps how many agents run at once, and starts nothing new when your Claude or Codex plan is nearly used up.
- **Keep your MCP servers as they are.** Tossup never proxies them. Agents connect directly, so when an app or its MCP server changes, Tossup doesn't have to. Only changes to the agents' own command-line apps can need an update.

For example, say you're making an open source game. Claude Code is modeling a tree in Blender while Codex builds a level in Godot. A third session also needs Blender, so it waits in line. When the tree is done, Tossup saves the scene and hands Blender over. When you want to playtest, you reserve Godot, and the agents wait for you.

> Early release. Windows only.

## See who has what

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/tray-dark.png">
  <img src="docs/tray.png" alt="The tray menu lists projects, who has each app and who is waiting">
</picture>

One owner at a time. Everyone else waits in line. No handoff while a call is unfinished.

## Agents

| | Claude Code | Codex | Antigravity |
| --- | --- | --- | --- |
| Takes turns with shared apps | Yes | Yes | Yes |
| Releases its apps when a session ends | Yes | Yes | No, ask it to or use the tray |
| Does factory tasks | Experimental | Experimental | Experimental |
| Factory stops near your usage limit | Yes | Yes | No, it doesn't report usage |
| Tested version | 2.1.334 | 0.179 | CLI 1.6.4 |

The desktop apps are not fully tested. Other agents aren't supported yet.

## Apps

Any app with an MCP server can be shared. An integration also opens, saves and closes it at each handoff.

| App | Integration |
| --- | --- |
| [Blender](SETUP.md#share-blender) 5.1 or later | Included |
| A background program, such as a development server | [Example to copy](examples/program.py) |
| [Any other app](SETUP.md#other-apps), such as Godot or Inkscape | None yet. You or the agent open and save it, or [write one](INTEGRATIONS.md) |

An integration works with one app, so it can need an update when that app changes.

## Factory

![The board shows tasks that need you, the backlog and the queue](docs/board.png)

Drag a task to the queue. An agent does it in its own Git worktree. Read its report, then merge it or send it back. Nothing is pushed. [Experimental](SETUP.md#factory).

## Install

With Python 3.12 or later and Git:

```powershell
git clone https://github.com/abreen/Tossup.git
cd Tossup
powershell -ExecutionPolicy Bypass -File .\setup.ps1
```

Then [share Blender](SETUP.md#share-blender) or [another app](SETUP.md#other-apps), and [connect your agents](SETUP.md#connect-your-agents).

[Setup](SETUP.md) · [Integrations](INTEGRATIONS.md) · [Design](ARCHITECTURE.md) · [Spec](spec)

MIT licensed. The board includes [OverType](web/THIRD-PARTY.txt) (MIT) and fonts under the [SIL Open Font License](web/fonts).
