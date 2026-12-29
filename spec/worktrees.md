# Worktrees

Each task works in its own Git worktree, on a branch named `task-NUMBER-` and
six characters. New worktrees are created beside the main checkout.

A worktree is kept after its task is [merged](merging.md), and the project's
next task can reuse it. It is reused only if it is clean, still at the reviewed
commit, holds no [claims](file-claims.md), has no reservation, and no app has
it open. Otherwise a new one is created. Nobody can claim files in it while it is
being reused.

## Clean

A worktree is clean when it has no uncommitted or untracked files, including in
submodules. The user's Git settings do not change this. A file that Git was told
to stop checking, with `assume-unchanged` or `skip-worktree`, must match its last
commit. If it does not, Tossup refuses and names it. Files left out by a sparse
checkout are fine.

## Back to the Backlog

Moving a task to the Backlog removes its worktree, so it no longer counts
towards the project's [`pool`](settings.md#factory), and ends its
[claims](file-claims.md). The branch, its commits and the task's history stay. It
is refused, and ignored files are confirmed, as for [Discard](#discard). A card
dragged there with files to confirm goes back, and says to use its page.

When the task is queued again, it gets a worktree on the same branch, and a new
agent that reads the history. A branch without commits of its own first moves up
to the project's latest. If the branch was deleted, the task gets a new one.
Files the branch changed must be claimed again before merging.

When an agent returns a task, the same happens by itself. If the worktree cannot
be removed, or has ignored files to confirm, the task goes to
Needs you. Its page shows the agent's reason and what is in the way.

A task that already had a worktree in the Backlog before this was added keeps it
until it is queued and moved back, or discarded.

## Discard

Discarding a task removes it and its worktree. The branch and its commits
stay, and its [history](task-history.md) is deleted. It is refused while the
worktree is not [clean](#clean), has a reservation, is open in an app, or is in
use by any other program.

Ignored files, such as build output, are listed first. An ignored folder is
listed by name, without its files. They are deleted only after that same list is
confirmed.

An interrupted Discard can be repeated. If Tossup itself stopped partway,
[recover](recovery.md) the worktree first. If some files could not be deleted,
the operator deletes the rest of the folder before repeating it. Once the folder
is gone, the task is removed only if its branch still exists and Git has not moved
the worktree.

If Tossup stops while starting a task, stopping that task records the worktree
that was made for it, so it can be resumed or discarded.
