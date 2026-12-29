# Blender

The included [integration](integrations.md) opens, saves and closes Blender
scenes. It uses the official MCP add-on, which has to be enabled with Auto Start
on. [Setup](../SETUP.md#share-blender) has the steps.

The target is a `.blend` file inside the session's worktree. It must exist.

| Moment | What happens |
| --- | --- |
| Granted | Blender starts with the scene, or the open Blender switches to it. A scene still open is loaded again if its file has changed |
| Before each call | The right Blender must have that scene open |
| Release | The scene is saved. Blender stays open |

**Save and close** in the [tray](tray.md), or the `close_blender` tool, also
closes Blender.

A call is refused when Blender is too busy to answer within 10 seconds.

Nothing unsaved is replaced. Switching or loading again is refused while the
open scene has changes, even ones made just before it. These and release are
refused while an image has unsaved paint, because saving a scene does not save
its images. That includes images nothing uses. Packing does not keep those, so
save them to a file or delete them.

## Files changed outside Blender

Git or another program can change a scene that is open in Blender. Release is
then refused, so the newer file is not overwritten. The owner either saves the
scene in Blender, which keeps Blender's version, or reverts it, which loads the
file. Then release works. The owner's own saves do not count as outside changes.

A scene with unsaved work whose file has changed is not handed to the next
owner. The operator saves or reverts it in Blender first.

Tossup may not know what Blender loaded, when Blender was open before Tossup
took it over or was updated. A file older than that Blender is safe. Otherwise
Tossup treats it as changed.

## Opened by the operator

A scene that the operator has open in another Blender is refused. So is any new
reservation while a Blender shows no file, since it could be anything. One that
appears later does not stop the owner's calls or release, unless it shows the
same scene. The operator can close it, or let Tossup take it over by giving its
process ID under **Reserve an app** in the tray. Save or revert the scene first if
Tossup asks.

A merge, or discarding a task, is refused while Blender has a scene open in one of
the worktrees involved. The reason names the scene. A Blender that Tossup did not
open and that shows no file also counts, and the reason says that its file is
unknown.

**Open for myself** in the tray reserves Blender and opens a scene for the
operator.

## Options

| Option | Default | Meaning |
| --- | --- | --- |
| `exe` | none | Full path of `blender.exe` |
| `port` | 9876 | The port set in the add-on |
| `arguments` | none | Extra arguments for starting Blender |
