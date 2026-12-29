# Integrations

Tossup can reserve any app by name with no integration. The owner then opens, saves and closes the app. An integration does that at each handoff. It is one Python class, named in `settings.json`.

[integrations/blender.py](integrations/blender.py) is a full example, and Tossup includes it. This is how [Setup](SETUP.md#share-blender) turns it on:

```json
{
  "servers": {"blender": "blender"},
  "apps": {
    "blender": {
      "module": "C:/Acme/tossup/integrations/blender.py",
      "class": "Blender",
      "options": {"exe": "C:/Program Files/Blender Foundation/Blender 5.3/blender.exe"}
    }
  }
}
```

To write your own, copy [examples/program.py](examples/program.py). It is much shorter, and keeps a background program such as a development server running in the owner's worktree.

The key under `apps` is the resource name. `module` is absolute or relative to the profile. Tossup creates the class with the profile folder followed by `options`. The module runs with your permissions, so only use code you trust. Run `tossup check` and reopen Tossup after a change.

## Required methods

`root` is the owner's worktree as a `Path`. `target` is the text given to `acquire`, such as `art/tree.blend`. Check that it stays inside the worktree. A null target reserves the resource without calling these methods.

| Method | When | What it must do | In Blender |
| --- | --- | --- | --- |
| `prepare(root, target)` | A reservation reaches the front of the queue | Open or switch the app. Return once it is ready. Refuse if that would lose unsaved work. | Starts Blender with the scene, or switches the open one. Loads a scene again if its file changed. Waits until the add-on answers. |
| `verify(root, target)` | Before every native call and lifecycle action | Confirm that the right process has the right target open. Keep it fast. The hook refuses the call after 45 seconds, which includes loading your class. | Asks Blender which file is open, and checks that the answer comes from its own process. Refuses after 10 seconds without one. |
| `release(root, target)` | The owner releases | Save and check the result. The app may stay open. | Refuses if painted images are unsaved or the file changed outside Blender. Saves the scene and leaves Blender open. |

Each hook, client and the desktop loads its own copy of the class. Keep shared state, such as a process ID, in the profile folder. Store the process creation time too, because Windows reuses IDs.

## Failures

The exception type decides what happens next.

- Raise `tossup.core.Refused` when the state is known and nothing is half done. A refused `prepare` ends the reservation. A refused `release` returns it to the owner. The text is shown to the agent, so say what to do next.
- Any other exception from `prepare`, `release` or `close` means the outcome is uncertain. The resource stays blocked until the operator uses Recover. Let timeouts and lost connections raise.
- A failed or slow `verify` before a native call only refuses that call.

Never report success because time has passed.

## Optional methods

| Method | Purpose |
| --- | --- |
| `close()` | Save, close and confirm the exit. Adds Save and close to the reservation’s tray menu. |
| `adopt(root, target, pid)` | Take over a process the operator already opened, after checking it. |
| `requirements(root, target)` | List other resources that must be reserved in the same request. |
| `conflicts(*trees)` | If the app has files open in these worktrees, return a short sentence naming them, without a final period, such as `Blender has C:\game\one.blend open`. The operator sees it. If the app cannot tell, say so. Otherwise return `None`. Checked before a merge, discard or worktree reuse. |
| `process()` | Return the `psutil.Process` or `None`. Stopping a worker then leaves the app running. |
| `asset_path(root, path)` | Turn an app's own asset name into a path in the worktree. Return other paths unchanged. |
| `recordings(tree, since)` | List recordings made since a Unix time, as `{"video": path, "marks": [text]}`, to attach to a worker's task. |
| `check()` | Raise if the setup is wrong. Run by `tossup check`. |
| `tools(api, c, who)` | Add lifecycle tools to Tossup's MCP server. |
| `tray(operator, name, row)` | Return a `pystray` menu item. `row` is the operator's reservation or `None`. |

Set `instructions` on the class to a few lines of text to tell agents what they cannot guess, such as what the target is. Tossup's MCP server adds it to its own instructions. Give each tool a docstring, because some clients show agents little else.

Add a tool only for something the app's own MCP server cannot do safely, such as closing it. Blender adds this one:

```python
def tools(self, api, c, who):
    @api.tool()
    def close_blender() -> str:
        """Save, close Blender and release the reservation."""
        c.release(who()[0], close="blender")
        return "released"
```

`who()` returns the calling session and its worktree. For an action that keeps the reservation, use `with c.operation(session, "blender") as (root, target):`. It verifies the app, refuses while a native call is open and blocks new calls until it ends. The failure rules above apply inside it.
