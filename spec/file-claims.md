# File Claims

Files that Git cannot merge, such as images and scenes, are changed in one
worktree at a time. A [project](projects.md) lists their extensions. An agent
claims files or folders with `checkout` before editing. A request for several
files gets all of them or none.

A claim is refused if another worktree holds the file or has changed it, or while
this worktree is being reused or [discarded](worktrees.md#discard).

Claims are separate from [reservations](reservations.md). They stay after an app
is released, and end when:

- The changed file matches the integration branch again, such as after a merge
- The integration branch gets a new version of an unchanged file
- The agent returns an unchanged file with `release_assets`
- The worktree is deleted

A claim follows a worktree that Git moves.

## Unverified claims

A claim is unverified if a different folder now stands in the worktree's place,
or if it was made by an early version that did not record the folder. Claims in
that project are refused until the operator has looked at the worktree and
released the claim with `tossup unclaim`. The refusal shows the exact command. A
verified claim cannot be released this way. Changes in the worktree still keep
others from claiming the file.

## Checking commits

`tossup staged` fails when a staged file needs a claim that this worktree does
not have. Files identical to the integration branch pass. It can run from a Git
pre-commit hook, which setup does not install. A [merge](merging.md) makes the
same check for every file the task changed.
