# Worktrees

Each task works in its own Git worktree, on a branch named `task-NUMBER-` and
six characters. New worktrees are created beside the main checkout.

A worktree is kept after its task is [merged](merging.md), and the project's
next task can reuse it. It is reused only if it is clean, still at the reviewed
commit, holds no [claims](file-claims.md), has no reservation, and no app has
it open. Otherwise a new one is created.

## Discard

Discarding a task removes it and its worktree. The branch and its commits
stay. It is refused while there are uncommitted files, a reservation, or an app
with the worktree open.

Ignored files, such as build output, are listed first. An ignored folder is
listed by name, without its files. They are deleted only after that same list is
confirmed.
