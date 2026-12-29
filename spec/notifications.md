# Notifications

While the [desktop app](tray.md) is open, it shows a Windows notification when
something changes. Windows removes it after a few seconds. Changes within the
same two seconds share one notification, with those that need you first.

| What changed | Notification |
| --- | --- |
| The [factory](factory.md) | Resumed or paused |
| A [task](tasks.md) | Started, needs you, ready for review, stuck, merged, not merged or returned to Backlog |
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

Long titles are shortened. When there are too many changes to show, the last
line says how many are left. Selecting a notification does not open the board.

Tossup has no setting for these. Mute them in Windows Settings, under System >
Notifications. Windows names a tray notification after the program that sent it,
so they appear there as **Python**. Muting that can also mute other apps that
use the same Python.
