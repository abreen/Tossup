# Reservations

A reservation gives one [session](sessions.md) the use of one or more shared
apps. Each app is a resource, named in [settings](settings.md#sharing-apps).

A request names every resource it needs, each with a target: a path the app
should open, or an empty string. It is granted all at once or not at all.
A null target reserves a resource without opening the app or allowing
[calls](native-calls.md) to it, such as to keep it quiet during a build.

A session has one reservation at a time. Changing the set of resources means
releasing first.

## Queue

Requests are granted in order. One waits only while an earlier request wants
any of the same resources, so unrelated work goes ahead. A worktree that is
being [merged](merging.md) or replaced also blocks requests from it.

A waiting request keeps its place until it is granted or cancelled. The session
that made it must keep asking, with `wait` or the same `acquire` (see [MCP
Tools](mcp-tools.md)).

## States

| State | Meaning |
| --- | --- |
| `queued` | Waiting |
| `preparing` | The app is being opened |
| `owned` | The session can use it |
| `busy` | A Tossup action, such as a build, is running |
| `releasing` | The app is being saved |
| `recovery` | The outcome is unknown. See [Recovery](recovery.md) |

When an action is refused with nothing half done, the reservation returns to
its last known state. Any other failure leads to `recovery`. The
session's calls and actions are then refused, and it is told to stop and ask the
operator.

## Release

Releasing is refused while a call is unfinished. Otherwise each app's
[integration](integrations.md) saves it, and the next request is granted. The
app may stay open. Without an integration, release only passes the turn on.

Time never ends a reservation.
