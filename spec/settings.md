# Settings

Settings are in `settings.json` in the [profile](profile.md). Restart Tossup
and open client sessions after editing them.

## Sharing apps

| Key | Meaning |
| --- | --- |
| `servers` | Required. Maps each MCP server name to a resource. Several servers can share one. |
| `native` | How to start those servers, for `tossup preview` and [workers](workers.md). Each must also be in `servers`. |
| `apps` | [Integrations](integrations.md), by resource: `module`, `class` and `options` |

## Factory

| Key | Default | Meaning |
| --- | --- | --- |
| `running` | 0 | Workers at once |
| `pool` | 2 | Worktrees in use per project |
| `usage` | 90 | Percent of a [usage window](usage-limits.md) at which new work stops |
| `default_model` | none | The model for tasks that name none |
| `models` | none | Models by name |
| `factory_prompt` | none | A file of instructions, relative to each worktree |

Each model has an `agent` (`claude`, `codex` or `antigravity`) and must have
`enabled` set to true. `model`, `effort`, `label` and `exe`, the client's
program, are optional.

## Board

| Key | Default | Meaning |
| --- | --- | --- |
| `port` | 18767 | The [board](board-server.md)'s port |
| `open_board` | false | Open the board when Tossup starts |
