# Tray

The desktop app lives in the Windows notification area. Its menu has:

- **Open board**, for a chosen [project](projects.md). Clicking the icon opens
  the last one.
- **Status**: reservations, the [factory](factory.md) and [usage
  windows](usage-limits.md)
- **Reservations**: every [reservation](reservations.md), with Release, Cancel
  or [Recover](recovery.md) as they apply. **Reserve** asks for one for the
  operator.
- **Projects**: register, archive and restore
- A menu for each app whose [integration](integrations.md) has one
- **Factory**: pause, resume and choose the default model
- **Quit**, which is refused while work is running

The menu is light or dark, as Windows was set when Tossup opened. It and the
tray's windows follow each display's scaling.

The operator waits in the same queue as agents. The operator can hold a
separate reservation for each app, and can take over an app that is already
open if its integration supports that.

The tray also shows [notifications](notifications.md) when something changes.

Reservations work without the desktop app. The board and factory need it.
