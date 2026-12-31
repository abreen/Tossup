# Tray

The desktop app lives in the Windows notification area. Its menu has:

- Each active [project](projects.md), which opens its [board](board.md), with
  the number of tasks in its Needs you row. The last one opened is bold.
  Clicking the icon opens it.
- **Pause factory** or **Resume factory**, with the number of
  [workers](workers.md) running
- Each [reservation](reservations.md): its app and who has it or waits for it.
  Those that need recovery come first. Each has Release, Cancel or
  [Recover](recovery.md) as they apply. A worker is shown by its task, and any
  other session by its worktree folder.
- **Reserve an app**, for the operator
- A menu for each app whose [integration](integrations.md) has one
- **More**
  - **Status**: reservations with their session IDs, the [factory](factory.md)
    and [usage windows](usage-limits.md)
  - **Default model**
  - **Projects**: register, archive and restore. An archived project's board
    opens from here.
- **Quit**, which is refused while work is running

A dot on the icon shows the most urgent state. It follows a change within a few
seconds.

| Dot | Meaning |
| --- | --- |
| Red | An app needs [recovery](recovery.md) |
| Amber | A task is in the [board](board.md)'s Needs you row |
| Green | A [worker](workers.md) is running, or an app is in use, by an agent or the operator |
| None | Nothing is running. Requests may be waiting. |

The menu is light or dark, as Windows was set when Tossup opened. It and the
tray's windows follow each display's scaling.

The operator waits in the same queue as agents. The operator can hold a
separate reservation for each app, and can take over an app that is already
open if its integration supports that.

The tray also shows [notifications](notifications.md) when something changes.

Reservations work without the desktop app. The board and factory need it.
