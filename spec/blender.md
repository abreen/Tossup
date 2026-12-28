# Blender

The included [integration](integrations.md) opens, saves and closes Blender
scenes. It uses the official MCP add-on, which has to be enabled with Auto Start
on. [Setup](../SETUP.md#share-blender) has the steps.

The target is a `.blend` file inside the session's worktree. It must exist.

| Moment | What happens |
| --- | --- |
| Granted | Blender starts with the scene, or the open Blender switches to it |
| Before each call | The right Blender must have that scene open |
| Release | The scene is saved. Blender stays open |

**Save and close** in the [tray](tray.md), or the `close_blender` tool, also
closes Blender.

Nothing unsaved is replaced. Switching is refused while the open scene has
changes. Release and switching are refused while an image has unsaved paint,
because saving a scene does not save its images.

## Opened by the operator

A scene that the operator has open in another Blender is refused. So is any
request while a Blender shows no file, since it could be anything. The operator
can close it, or take it over by giving its process ID under **Reserve** in the
tray.

**Open for myself** in the tray reserves Blender and opens a scene for the
operator.

## Options

| Option | Default | Meaning |
| --- | --- | --- |
| `exe` | none | Full path of `blender.exe` |
| `port` | 9876 | The port set in the add-on |
| `arguments` | none | Extra arguments for starting Blender |
