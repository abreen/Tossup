# Notifications

While the [desktop app](tray.md) is open, it shows a Windows notification when
something changes. Windows removes it after a few seconds. Changes within the
same two seconds share one notification, with those that need you first.

| What changed | Notification |
| --- | --- |
| The [factory](factory.md) | Resumed or paused |
| A [task](tasks.md) | Started, needs you, ready for review, stuck, stopped, merged, not merged or returned to Backlog |
| A [permission request](permissions.md) | Permission needed |
| A [reservation](reservations.md) | An app is in use, ready for you, free or needs [recovery](recovery.md) |

An app in use is shown with its worker's task, or the name of the session's
worktree folder.

Nothing is shown for:

- What was already true when Tossup opened
- Tasks you move to the queue or the Backlog
- Requests that are waiting or cancelled
- An app released while another session waits for it. The next notification
  names the new owner.
- Anything that changes and changes back within two seconds

The first change is the headline, with up to four more under it. Long titles are
shortened, and the last line says how many changes are left out. Windows shows
one notification at a time, so later ones can wait a few seconds. Selecting one
opens the board, as clicking the [tray](tray.md) icon does.

Tossup has no setting for these. Mute them in Windows Settings, under System >
Notifications, where they are listed as Tossup. `setup.ps1` registers that name
and the icon. Without it, Windows may show another name or nothing.
