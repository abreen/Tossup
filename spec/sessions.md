# Sessions

Every client session has its own identity, even when several work in one
folder.

An interactive session is identified by its client's session ID. The
[hook](hooks.md) reports the ID of each call to Tossup, and Tossup matches it to
the call it receives. A call that no hook reported is refused, and so is one
whose ID another session of the same client is using.

A [factory](factory.md) worker gets its own key when it starts, in
`TOSSUP_SESSION`. The operator's own reservations use the name `operator`, or
`operator:` and the resource.

A session works in the checkout it is currently in. That is the nearest parent
folder containing `.git`, or the folder itself.

## Ending

When an interactive session ends, its reservation is [released](reservations.md#release)
in the background. One that the session makes after that is not affected. If a
call is unfinished, the reservation stays for [recovery](recovery.md). Antigravity, and a client that
crashes, report nothing, so the operator releases or cancels for it in the [tray](tray.md).
