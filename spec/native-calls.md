# Native Calls

Agents call each app's own MCP server directly. Tossup never sees or changes
what is sent. A [hook](hooks.md) in the client asks Tossup before each call and
reports when it ends.

A call is allowed when the session [owns](reservations.md) the app with a
target, is working in the worktree that reserved it, and the app's
[integration](integrations.md) confirms that the right process and file are
open. It is then recorded as unfinished until the client reports its end.
Any tool on the server is allowed, including ones Tossup has never seen.

## Calls that never report an end

Clients report nothing for some denied or failed calls. In Claude Code and
Antigravity, these are settled when the same agent, in the same turn, does
either of these:

- Makes another call to Tossup, because clients run those in order
- Finishes the turn

A [worker](workers.md) that closes proves nothing more than this. It never settles an interrupted call, or one that started after the report
did. It proves nothing in Codex, where a script can go on, and even end its
turn, while its call still runs.

## Session logs

Where the client's reports cannot prove that a call ended, Tossup looks for its
result in the client's own session log:

- **Codex** calls that it never reported. The log must show that the server
  answered, even with an error, or that the user rejected the call. A timeout
  proves nothing
- **Claude Code** calls that moved to the background. Claude does this after two
  minutes, or when a message arrives, and reports the call as finished at once.
  The log must show that the task completed, or failed with an error from the
  server. A timeout or a lost connection proves nothing

Tossup looks when the agent next calls Tossup, when a turn or subagent ends,
when a later turn uses an app, and when the session ends. Until then the call
stays open, and a background call shows as waiting in Status. A background task
that is stopped, or whose outcome Claude does not know, needs
[Recover](recovery.md).

These logs are private formats, tested with Claude Code 2.1.334 and Codex
0.179. A log that is missing or has changed proves nothing. A client update can
therefore cause more recoveries, but not hand an app over early. The exceptions
are Claude's messages that it moved a call to the background or stopped waiting
for one. If their wording changes, Tossup takes the call as finished.

## Reused IDs

A call is refused if its ID belongs to one that is still unfinished. A late
report about an earlier call does not end a newer one with the same ID. Codex
names the turn in each report, and it must match. Claude Code names only its
latest prompt, so there Tossup compares when the report and the call began.

## Interrupted calls

Stopping a turn, or closing the client, does not prove that the app stopped
working. A call left open by an earlier turn, or by a Codex turn that ended, is
marked as interrupted. It stays open until the client reports or logs its end,
or the operator uses [Recover](recovery.md). Rejecting a call in a way that stops the turn looks the
same.

A call that Claude Code stops waiting for, such as after a timeout or a lost
connection, is marked in the same way. Tossup knows these by Claude's own error
messages.

This depends on the turn ID that clients send. A call without one is refused.
Claude Code sends none until the first message after it starts or resumes.
Antigravity reports the start of each turn instead.
