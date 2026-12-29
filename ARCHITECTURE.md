# Tossup

Tossup coordinates humans and agents sharing local development resources. Applications provide their own tools.

## Connections

Each client connects to Tossup for coordination and directly to each application's native MCP server for work. The native server owns discovery, schemas, execution, errors, images and future tools. An ordinary new upstream tool must work without a Tossup change.

A client hook asks Tossup whether this session owns the mapped resource. It supplies session identity and server identity. The client retains its normal permission checks. Tossup never needs the application payload for this decision. Denials explain how to acquire access. A client's worktree alone cannot identify the owner. Desktop apps start sessions without Tossup, so the hook also reports each Tossup tool call. The coordination server matches the call ID, or the conversation ID that Antigravity sends, to that session and refuses unreported calls.

A successful check starts an in-flight operation. Completion ends it. A report that began before an operation did cannot be about it, even if the client reused an ID. Clients send no completion for some failed or denied calls. Claude and Antigravity run Tossup calls in order, so a later one from the same agent in the same turn proves its earlier calls returned. So does the end of that turn. A later turn does not, because clients report nothing for an interrupted call. In Codex, order proves nothing, because a script can go on while its call runs. Claude can report a long call as complete when it only moved it to the background. In those two cases, Tossup looks for the call's result in the session log that the client names. That format is private, so anything missing or unfamiliar there proves nothing. A client change can then cause extra recoveries, but not an early handoff. The exceptions are the messages by which Claude says that it moved a call or stopped waiting for one. Tossup must recognize them. Interrupting, stopping or closing a client proves nothing, because the application may still be working. Otherwise a missing completion requires reconciliation before handoff. Verify each client's identity and completion events before relying on its hooks. The hook answers before the client's own time limit, in the client's own format, whatever goes wrong. Only a demonstrated client limitation justifies a transparent forwarding fallback. It must preserve native calls and results. Clients lacking reliable enforcement cannot run unattended on shared applications.

## Ownership

One scheduler handles interactive sessions, factory workers and the operator. Sessions have distinct identities even in one checkout. A reservation covers an exclusive resource or an atomic set. Queue conflicting requests fairly, permit independent work and avoid holding one resource while waiting to upgrade to a conflicting set.

Resources move from available through preparation to owned, then through release to available. A known refusal returns to the previous state. An uncertain result blocks reuse until recovery. Git runs outside the database transaction so slow repositories never stall other sessions. Human-opened applications belong to the operator until explicitly released. Verify process, document and worktree before access. Never infer completion from elapsed time. Release may leave a healthy application open.

## Responsibilities

- The core owns sessions, projects, worktrees, reservations, contention and recovery state. A resource can be registered by name and server mapping alone. The core works without integrations.
- Optional integrations inspect, prepare, save, close and recover applications. They handle dirty data, process replacement, builds, play mode and resource conflicts as applicable. Preserve unsaved work across handoff. Verify outcomes before transferring ownership.
- Agents use status, acquire, release and waiting plus directly named lifecycle actions when available. Native tools remain on their own connections. Asset claims persist independently of application locks.
- The board and factory manage tasks, worktrees, review, permissions, usage policy and merging. Workers use the same reservations as interactive clients. The tray exposes ownership, queue, release and recovery.

This design assumes cooperative local agents. Hooks cannot isolate arbitrary code running under a shared OS account. Keep user permission policy independent of resource ownership.
