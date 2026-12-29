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

Clients report nothing for some denied or failed calls. These are settled when
the same agent, in the same turn, does either of these:

- Makes another call to Tossup, because clients run those in order
- Finishes the turn

A [worker](workers.md) that closes proves nothing more than this.

## Interrupted calls

Stopping a turn, or closing the client, does not prove that the app stopped
working. A call left open by an earlier turn is marked as interrupted. It stays
open until the client reports its end or the operator uses
[Recover](recovery.md). Rejecting a call in a way that stops the turn looks the
same.

This depends on the turn ID that clients send. A call without one is refused.
Claude Code sends none until the first message after it starts or resumes.
Antigravity reports the start of each turn instead.
