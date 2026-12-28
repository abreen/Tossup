# Hooks

Hooks in Claude Code and Codex run `tossup hook`. Only calls to Tossup and to
the servers in [settings](settings.md#sharing-apps) are matched.

| Event | Effect |
| --- | --- |
| Before a tool call | Allows or refuses a [native call](native-calls.md), or records who is calling Tossup |
| After a tool call | Marks the call as finished |
| End of a turn or subagent | Settles that turn's calls |
| End of a session | [Releases](sessions.md#ending) its reservation |

If Tossup refuses a call or cannot check it, the agent is told why and the call
does not run. A hook that the client skips, or that cannot start, refuses
nothing.

Clients replace spaces and punctuation in server names. Hooks match the
client's spelling.

## Installing

Setup installs no hooks. `tossup preview claude` and `tossup preview codex`
print the entries to add, for the operator to merge. Codex must also be told to
trust them. Print them again after changing `servers` or `native`.

## Antigravity

Experimental. The same command answers Antigravity's own hook format. It
refuses every shared app, because Antigravity cannot hold a reservation.
