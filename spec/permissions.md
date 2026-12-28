# Permission Requests

When a [worker](workers.md)'s client will not run something by itself, the
operator is asked on the [board](board.md). The task moves to Needs you and the
worker waits.

The request shows exactly what would run, as plain text. Allowing applies to
that one request. Denying needs a reason, which Claude Code and Codex agents
see. Antigravity agents are only told that the request was denied. A request
that nobody answers is denied after 50 minutes.

## Asking again

An agent can ask once more about its latest denial, with an explanation. The
board marks this as Insisting and shows the earlier reason. If it is allowed,
the agent may repeat the same action once. A request that ran out of time
cannot be asked again this way.

Stopping a worker denies its open request.
