# Workers

A worker is an installed client that the [factory](factory.md) runs for one
task. It is told to stay on its branch, use [reservations](reservations.md),
commit, release, and then submit or ask. It never merges or pushes.

It runs the client's own command-line app without a window, with the operator's
sign-in. The work counts against that plan, or is charged at API prices if the
client uses an API key.

It starts with the task's title, description, and everything the operator and
earlier workers wrote. A project can add instructions with
[`factory_prompt`](settings.md#factory), a file inside its worktree.

| Client | How it runs |
| --- | --- |
| Claude Code | Auto mode |
| Codex | Workspace sandbox, without network access. It starts only if Tossup's [hooks](hooks.md) are trusted, and stops if they did not check a call to a shared app |
| Antigravity | Asks before edits and commands. It stops if Tossup's [hooks](hooks.md) do not run |

Tossup's tools and the shared servers need no approval, because reservations
guard them. Anything else the client does not allow becomes a
[permission request](permissions.md).

Antigravity workers use their own settings folder, `antigravity` in the
[profile](profile.md), with a copy of the operator's `GEMINI.md`. Other personal
Antigravity settings do not apply to them.

Stopping a worker closes the client and what it started, except apps that
Tossup opened. This also works after Tossup was restarted. If something does not
close, Stop says which process and the task stays Working, so it can be tried
again. If the client had already gone, Tossup cannot find what it left running. A Stop meant for an earlier run of the task is refused.

When the client has closed, Tossup releases what it had reserved. An app with an
unfinished call, or that Tossup was still opening or saving when the worker was
stopped, stays for [recovery](recovery.md) instead. So does one with an
unfinished call after the client ended normally.

The client's error output is kept in `worker-NUMBER.log` in the
[profile](profile.md).
