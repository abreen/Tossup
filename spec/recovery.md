# Recovery

Some outcomes cannot be known, such as an [interrupted
call](native-calls.md#interrupted-calls), a call whose end the client's [session
log](native-calls.md#session-logs) does not show, or an app that stopped
answering. The
app then stays reserved until the operator has looked at it.

**Recover**, in the [tray](tray.md), removes the reservation and the records of
its unfinished calls. It asks for confirmation first, and says what to look at
in the app. It does not check, save or close anything. Status in the tray shows
the error that led to it. It applies only to the exact reservation that was shown, so
a newer one from the same session is safe.

Actions still running when a reservation is recovered cannot change the
reservation that replaces it. Neither can a late report about one of its
[calls](native-calls.md#reused-ids).

An interrupted [merge](merging.md) is recovered the same way. Its task returns
to Review.
