# Tasks

A task is a piece of work for a [factory](factory.md) agent. It has a title, an
optional [Markdown](markdown.md) description, a number that never changes, and a
[history](task-history.md).

| Stage | Meaning | Shown on the [board](board.md) |
| --- | --- | --- |
| Backlog | Not scheduled | Backlog |
| Ready | Waiting for a worker | Queue, Next |
| Working | An agent is on it | Queue, Now |
| Needs you | The agent asked something, or its task could not be [returned to the Backlog](worktrees.md#back-to-the-backlog) | Needs you |
| Review | Finished, not merged | Needs you |
| Stuck | The agent failed or was stopped | Needs you |
| Merging | Being [merged](merging.md) | Queue, Now |
| Done | Merged | Done |

A task with an open [permission request](permissions.md) is also shown under
Needs you.

Only the operator can put a task in the queue. Agents can add tasks to the
Backlog. The queue is one order for all projects, and a board shows its own
project's part of it.

A task can be edited or reordered only in Backlog and Ready. It can also be moved
to the Backlog from Needs you, Review and Stuck, which
[frees its worktree](worktrees.md#back-to-the-backlog). Changes based on an
outdated stage are refused, and so is an edit when someone else has changed the
title or description since it was opened. A task cannot be queued while its
project is [archived](projects.md#archiving). Titles are limited to 200
characters and descriptions to 20,000.

A task is submitted for Review only from a [clean](worktrees.md#clean) worktree on
its own branch. Otherwise it is Stuck, with the reason on its [page](task-page.md#stuck).

A task without a worktree can be deleted. One with a worktree is
[discarded](worktrees.md#discard).
