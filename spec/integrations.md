# Integrations

An integration is an optional local Python class that opens, checks, saves and
closes one app during a handoff. Without one, a resource is only a name to
[reserve](reservations.md), and whoever holds it looks after the app.

[Blender](blender.md) is included.
[examples/program.py](../examples/program.py) runs a background program, such
as a development server. [INTEGRATIONS.md](../INTEGRATIONS.md) lists the methods
and how to write one.

- An integration runs with the operator's permissions. It is trusted code.
- Raising `Refused` means nothing is half done. Any other error means the
  outcome is unknown and leads to [recovery](recovery.md).
- It can tell agents how to use its app. See [MCP
  Tools](mcp-tools.md#what-agents-are-told).
- Each hook, client and the desktop loads its own copy, so shared state belongs
  in the profile folder.
- It can refuse a [merge](merging.md) or [discard](worktrees.md#discard) while
  the app has files open there.
