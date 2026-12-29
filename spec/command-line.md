# Command Line

| Command | Purpose |
| --- | --- |
| `tossup` | Open the desktop app |
| `tossup check` | Check the settings, database and [integrations](integrations.md), and say which clients can use them |
| `tossup status` | Print the [reservations](reservations.md) |
| `tossup preview claude`, `codex` or `antigravity` | Print the client's [hook](hooks.md#installing) and server entries |
| `tossup projects` | List [projects](projects.md) |
| `tossup register NAME PATH [EXTENSIONS]` | Register a project |
| `tossup archive NAME`, `tossup restore NAME` | Archive or restore a project |
| `tossup staged` | Check staged files for [claims](file-claims.md#checking-commits) |
| `tossup unclaim NAME FILE` | Release an [unverified claim](file-claims.md#unverified-claims) after inspecting its worktree |

Clients and the Start menu run `hook`, `mcp`, `end` and `desktop`.

`check` fails if a setting is wrong, or if a client that an enabled model needs
cannot use the settings.

A refused command prints the reason and exits with code 2.
