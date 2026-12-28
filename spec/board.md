# Board

The board is a web page for one [project](projects.md)'s [tasks](tasks.md). Open
it from the [tray](tray.md). [Board Server](board-server.md) covers how it is
served.

- **Needs you** is a row at the top, longest wait first. It is hidden when
  empty.
- **Backlog** holds unscheduled tasks. See [Backlog](backlog.md).
- **Queue** opens from the right. See [Queue](queue.md).
- **Done** lists finished tasks by date, latest first, 40 at a time.

Selecting a card opens its [task page](task-page.md).

Each project has a red, green or blue header, chosen from its name. The board
follows the system's light or dark theme and its reduced motion setting.

## Updates

The board checks for changes every 1.5 seconds. It waits while a card is
pressed or dragged, a section is being renamed, or a change is being saved.

A change appears at once and is undone if Tossup refuses it. The reason shows
where the change was made. If the connection is lost, the board stays on screen
and New task reads Offline.

## Narrow windows

- 1000 pixels or less: the queue covers the page instead of sitting beside it
- 700 or less: the header shows the tabs and icons only, and a task's buttons
  move to the bottom
- 620 or less: cards are in one column
