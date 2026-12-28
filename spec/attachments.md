# Attachments

A worker can attach files from its worktree to a note. Images (`.jpg`, `.jpeg`,
`.png`, `.webp`), recordings (`.mp4`, `.mov`, `.webm`), `.wav`, `.txt` and `.log`
are accepted. They are copied to `attachments` in the [profile](profile.md), so
they outlast the worktree. Identical files are stored once.

Opening an attachment on the [task page](task-page.md) uses the default Windows
app.

## Recordings

An [integration](integrations.md) can add recordings made during a run, with
timestamps. They play on the task page, one at a time. Selecting a timestamp
jumps to it, and the current one is marked as the video plays.
