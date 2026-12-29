# Factory

The factory gives queued [tasks](tasks.md) to agents. It is experimental. It
starts paused every time Tossup opens, and is resumed and paused in the
[tray](tray.md). Pausing lets running workers finish. No task starts after it.

It takes the first task in the queue that can start. A task is passed over when:

- Its model is missing or not enabled
- Its provider has reached a [usage limit](usage-limits.md)
- Its project already has `pool` worktrees in use

At most `running` workers run at once. See
[settings](settings.md#factory) for these values.

Each task gets its own [worktree](worktrees.md) and a [worker](workers.md).

## How a run ends

| What happened | Stage |
| --- | --- |
| Submitted, with everything committed | Review |
| Submitted, with uncommitted changes | Stuck |
| Asked a question, or stopped without reporting | Needs you |
| Returned the task | Backlog, or Needs you if its [worktree could not be freed](worktrees.md#back-to-the-backlog) |
| Failed, was stopped, or kept a reservation | Stuck |

The worker's reservation is released when it ends. Answering a question or
sending work back puts the task at Ready again. The next worker continues the
same conversation in the same worktree. A task that went
[back to the Backlog](worktrees.md#back-to-the-backlog) starts a new one.
