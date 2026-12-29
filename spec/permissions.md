# Permission Requests

When a [worker](workers.md)'s client will not run something by itself, the
operator is asked on the [board](board.md). The task moves to Needs you and the
worker waits.

The request shows exactly what would run or change, as plain text: the command
and its folder, or each file and its changes. If Tossup cannot show it, the
request is refused without asking and the agent is told why.

Allowing applies to that one request. When Codex asks for wider access instead,
the request says how long it lasts. Denying needs a reason, which the agent
sees. A request that nobody answers is denied after 50 minutes.

If the request on screen is replaced by another, nothing pressed or focused for
the first one answers the second.

## Asking again

An agent can ask once more about its latest denial, with an explanation. The
board marks this as Insisting and shows the earlier reason. If it is allowed,
the agent may repeat the same action once. A request that ran out of time
cannot be asked again this way.

Stopping a worker denies its open request.
