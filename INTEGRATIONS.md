# Integrations

Tossup can reserve any resource by name with no integration. The owner then opens, saves and closes the application. An integration does that during handoff. It is one local Python class, named in `settings.json`.

[examples/program.py](examples/program.py) keeps one background program running in the owner's worktree. To use it, map the MCP server that works with the program and add the class:

```json
{
  "servers": {"dev-server": "program"},
  "apps": {
    "program": {
      "module": "C:/path/to/tossup/examples/program.py",
      "class": "Program",
      "options": {"command": ["node", "server.js"]}
    }
  }
}
```

The key under `apps` is the resource name. `module` is absolute or relative to the profile. Tossup creates the class with the profile folder followed by `options`. The module runs with your permissions, so only use code you trust. Run `tossup check` and reopen Tossup after a change.

## Required methods

`root` is the owner's worktree as a `Path`. `target` is the text given to `acquire`, usually a file inside that worktree. Check that it stays inside. A null target reserves the resource without calling these methods.

| Method | When | What it must do |
| --- | --- | --- |
| `prepare(root, target)` | A reservation reaches the front of the queue | Open or switch the application. Return once it is ready. Refuse if that would lose unsaved work. |
| `verify(root, target)` | Before every native call and lifecycle action | Confirm that the right process has the right target open. Keep it fast. The hook has 60 seconds. |
| `release(root, target)` | The owner releases | Save and check the result. The application may stay open. |

Each hook, client and the desktop loads its own copy of the class. Keep shared state, such as a process ID, in the profile folder. Store the process creation time too, because Windows reuses IDs.

## Failures

The exception type decides what happens next.

- Raise `tossup.core.Refused` when the state is known and nothing is half done. A refused `prepare` ends the reservation. A refused `release` returns it to the owner. The text is shown to the agent, so say what to do next.
- Any other exception from `prepare`, `release` or `close` means the outcome is uncertain. The resource stays blocked until the operator uses Recover. Let timeouts and lost connections raise.
- A failed `verify` before a native call only refuses that call.

Never report success because time has passed.

## Optional methods

| Method | Purpose |
| --- | --- |
| `close()` | Save, close and confirm the exit. Adds Save and close to the reservation’s tray menu. |
| `adopt(root, target, pid)` | Take over a process the operator already opened, after checking it. |
| `requirements(root, target)` | List other resources that must be reserved in the same request. |
| `conflicts(*trees)` | Return true if the application has files open in these worktrees. Checked before a merge, discard or worktree reuse. |
| `process()` | Return the `psutil.Process` or `None`. Stopping a worker then leaves the application running. |
| `asset_path(root, path)` | Turn an application's own asset name into a path in the worktree. Return other paths unchanged. |
| `recordings(tree, since)` | List recordings made since a Unix time, as `{"video": path, "marks": [text]}`, to attach to a worker's task. |
| `check()` | Raise if the setup is wrong. Run by `tossup check`. |
| `tools(api, c, who)` | Add lifecycle tools to Tossup's MCP server. |
| `tray(operator, name, row)` | Return a `pystray` menu item. `row` is the operator's reservation or `None`. |

Add a tool only for something the application's own MCP server cannot do safely, such as closing it:

```python
def tools(self, api, c, who):
    @api.tool()
    def close_program() -> str:
        """Close the program and release the reservation."""
        c.release(who()[0], close="program")
        return "released"
```

`who()` returns the calling session and its worktree. For an action that keeps the reservation, use `with c.operation(session, "program") as (root, target):`. It verifies the application, refuses while a native call is open and blocks new calls until it ends. The failure rules above apply inside it.
