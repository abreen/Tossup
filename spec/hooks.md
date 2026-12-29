# Hooks

Hooks in Claude Code, Codex and Antigravity run `tossup hook`. Only calls to
Tossup and to the servers in [settings](settings.md#sharing-apps) are checked.

| Event | Effect |
| --- | --- |
| Before a tool call | Allows or refuses a [native call](native-calls.md), or records who is calling Tossup |
| After a tool call | Marks the call as finished, unless it moved to the background |
| End of a turn or subagent | Settles that turn's calls, where [that proves they ended](native-calls.md#calls-that-never-report-an-end) |
| End of a session | [Releases](sessions.md#ending) its reservation |

If Tossup refuses a call or cannot check it, the agent is told why and the call
does not run. This includes an event it cannot read, broken
[settings](settings.md) and a check that takes over 45 seconds.

Tossup cannot answer for a hook that does not start. Claude Code then refuses
the call too, from version 2.1.295. Codex and Antigravity can let it run. No
client asks a hook that is turned off or not trusted.

## Server names

Clients replace spaces and punctuation in server names. Hooks match the
client's spelling, so two apps' servers must not look alike:

- `one.two`, `one-two` and `one_two` count as the same. Codex replaces hyphens
  too
- A name must not start with another and two underscores, such as `app` and
  `app__two`, or with `tossup__`
- Antigravity also ignores case, and one underscore is enough

Tossup refuses all calls from a client that could confuse two names, and says
which to change. Servers that share an app may look alike.

## Installing

Setup installs no hooks. `tossup preview` with `claude`, `codex` or
`antigravity` prints the entries to add, for the operator to merge. Codex must
also be told to trust them. Print them again after changing `servers` or `native`,
and after an update that changes them. Then trust them again in Codex, and
restart open sessions and Tossup itself.

Hooks always run the installed Tossup, even in a project that has its own
`tossup` package.

## Antigravity

Its command ends in `antigravity`, so that Tossup answers in its format even
when it cannot read the event. Three things differ:

- It has no event for the end of a session, so closing it releases nothing
- It does not say when a call is cancelled. Tossup finds out when the next turn
  starts, and treats the call as [interrupted](native-calls.md#interrupted-calls)
- It needs an open folder, so that Tossup knows which checkout it works in
