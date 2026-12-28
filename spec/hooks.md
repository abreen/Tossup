# Hooks

Hooks in Claude Code, Codex and Antigravity run `tossup hook`. Only calls to
Tossup and to the servers in [settings](settings.md#sharing-apps) are checked.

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

Setup installs no hooks. `tossup preview` with `claude`, `codex` or
`antigravity` prints the entries to add, for the operator to merge. Codex must
also be told to trust them. Print them again after changing `servers` or `native`.

## Antigravity

The same command answers Antigravity's own hook format. Three things differ:

- It has no event for the end of a session, so closing it releases nothing
- It does not say when a call is cancelled. Tossup finds out when the next turn
  starts, and treats the call as [interrupted](native-calls.md#interrupted-calls)
- It needs an open folder, so that Tossup knows which checkout it works in
