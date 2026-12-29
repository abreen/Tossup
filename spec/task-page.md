# Task Page

Selecting a card opens the task in place of the [board](board.md)'s cards, with
its [history](task-history.md) beside or below it. Escape, the browser's Back or
a tab returns to the board.

| Stage | What it offers |
| --- | --- |
| Backlog | Edit, add to the queue, delete or [discard](worktrees.md#discard) |
| Ready | Edit, move to the Backlog, delete |
| Working | Stop |
| Needs you | The question and a reply, [move to the Backlog](worktrees.md#back-to-the-backlog) |
| Stuck | [What happened](#stuck), add to the queue with optional instructions, move to the Backlog, discard |
| Review | The report, [merge](merging.md), send back, move to the Backlog, [discard](worktrees.md#discard) |
| Done | The report, discard |

A reply, instructions or a reason for denial is written beside the button that
sends it.

A [permission request](permissions.md) is shown first, with Allow and Deny. A new task can go to the Backlog or straight to the queue. In an archived
[project](projects.md), tasks can be edited but not added to the queue.

[Attachments](attachments.md) and recordings are shown with the description.

## Stuck

The page says whether you stopped the agent or something went wrong, and why.
The card and the heading read Stopped or Stuck. If the agent had asked a
question first, the page shows that too.

If the agent left an app that needs [recovery](recovery.md), the page names it
and says what to do. That goes away once the app is recovered.

## Drafts

Unsaved words stay through leaving the page, reloading or restarting Tossup,
for as long as the browser tab is open. If a worker takes a task while it is
being edited, the edits stay on screen and saving explains the refusal.

What is typed while a task is being saved stays in its editor, unsaved. New
tasks, replies, instructions and reasons are sent once, so their fields take no
typing until Tossup answers.

If a title or description is saved elsewhere while it is being edited here, the
page shows that version above the draft. The next save is refused and says so.
Saving again replaces the version shown.

## Confirmation

A confirmation is for the work on screen. If the stage, the worker, the reviewed
commit or the request changes, it closes and focus returns to the task.

Delete, Discard and Stop turn into their own confirmation, such as "Delete task
31?". Pressing again confirms. Escape or moving away cancels. Merge and Send back
ask in place of the page's buttons.
