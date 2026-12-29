# MCP Tools

Tossup's own MCP server gives agents these tools. [Integrations](integrations.md)
can add more.

| Tool | Purpose |
| --- | --- |
| `status` | Resources, reservations and this session's ID |
| `acquire` | Request a [reservation](reservations.md) |
| `wait` | Keep waiting for it |
| `release` | Release it, or leave the queue |
| `checkout` | [Claim files](file-claims.md) for this worktree |
| `release_assets` | Return unchanged claims |
| `claims` | List a project's claims |
| `draft_task` | Add a [task](tasks.md) to the Backlog |

Factory [workers](workers.md) also have:

| Tool | Purpose |
| --- | --- |
| `task_read` | The task and its history |
| `task_note` | Add a note, with [attachments](attachments.md) |
| `task_ask` | Ask the operator and stop |
| `task_finish` | Submit for review |
| `task_reject` | Return the task to the [Backlog](worktrees.md#back-to-the-backlog) with a reason |
| `task_insist` | Ask again about a [denial](permissions.md#asking-again) |

## What agents are told

Tossup's server tells each agent when to acquire, wait, release and ask the
operator. An [integration](integrations.md) can add how to use its app. Projects
do not need to repeat this in their own instructions, except for clients that
do not show it.

Claude Code shows its agent all of it. Codex shows about the first 250
characters, so the main rules come first. We have not checked Antigravity. Each
tool also has its own description.

Refusals also say what to do next, because agents can miss or forget
instructions.

## Approve

Claude Code itself uses `approve` to pass on [permission
requests](permissions.md). It is not meant for agents.
