# Projects

A project is a Git repository registered with Tossup under a name. Registering
takes the main checkout, on the branch that work is merged into. That branch
becomes the project's integration branch. All worktrees of the repository
belong to the project.

File extensions are optional. They choose which files need a
[claim](file-claims.md), in upper or lower case.

Projects are registered in the [tray](tray.md) or on the
[command line](command-line.md).

## Archiving

An archived project gets no new tasks, claims or workers, and its Backlog cannot
be queued. Archiving is refused while the project has a reservation, or a task
that is neither in the Backlog nor Done. Restoring makes it active again.
