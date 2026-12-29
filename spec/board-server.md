# Board Server

The desktop app serves the [board](board.md) at `127.0.0.1`, on port 18767 unless
[settings](settings.md) say otherwise. Other computers cannot reach it.

Every launch creates a new key. The [tray](tray.md) opens the board with the key
in the address. The page stores it in the browser and removes it from the
address. A request for data without the current key is refused, so after a
restart the board asks to be opened from the tray again.

The page can read one project's board, change its tasks and sections, answer
[permission requests](permissions.md) and stop a worker. Anything else is
refused. Reservations, projects and pausing the factory are in the tray only.
An address without a project opens the first one that is not archived.

The page is one file, `tossup/board.html`, built from `web/`. It loads nothing
from the internet.
