# Tossup

Tossup coordinates local applications across Git worktrees. A SQLite file in one operator profile holds reservations, unfinished calls, projects, asset claims, worker approvals and the board. Each client talks directly to the application's MCP server. The desktop provides the tray, browser board and factory. Interactive reservations also work when the desktop is closed.

## Windows quick start

Use Python 3.12 or later and Git. Run these commands in PowerShell from this checkout with an unused profile directory.

```powershell
.\setup.ps1
$env:TOSSUP_HOME = Join-Path $PWD '.runtime\trial'
New-Item -ItemType Directory $env:TOSSUP_HOME -ErrorAction Stop
'{"servers":{"device-server":"device"},"running":0}' |
  Set-Content -Encoding ascii "$env:TOSSUP_HOME\settings.json"
$tool = (Resolve-Path .\.venv\Scripts\tossup.exe).Path
& $tool check
& $tool desktop
```

Open the board from the tray. Choose Manage for projects, reservations, recovery and factory controls. Drag cards between Backlog and Ready or use Alt and the arrow keys to reorder them. Select History to review notes and recordings.

Register a primary Git worktree there or use `& $tool register NAME PATH .bin`. The optional extensions select files requiring checkout. Use `archive NAME` and `restore NAME` to pause or resume a project. The optional `staged` command checks the staged set from a checkout root. Setup installs no Git or agent hooks.

The tray shows Status, application menus supplied by local integrations, and Factory controls. Open for myself waits in the same queue as agents. Cancel request withdraws a pending request. Release to agents saves and frees just that application. Default model persists in the local profile and leaves account enablement and usage limits unchanged.

For startup use `.\startup.ps1 -ProfilePath $env:TOSSUP_HOME`. Supply `-Remove` to undo it. The shortcut points to this checkout. Keep the virtual environment in place.

## Clients

In a shell with the same profile and tool path, change to a worktree root. Run `& $tool run codex` or `& $tool run claude` for each session. These supply launch flags for the coordination server and hooks. Review the commands with `preview codex` or `preview claude`. Trust the two hooks in Codex under `/hooks` before sharing anything. Check both clients against a harmless tool first. Clients may skip disabled, failed or untrusted hooks. A shared OS account requires cooperative use.

Map the exact MCP server name to a resource under `servers`. The example assumes an existing server named `device-server`. To supply its command from this profile, add `"native":{"device-server":{"command":"example-server","args":[]}}`. Avoid duplicate registrations. Desktop workers need the native entries supplied explicitly. Optional `apps` entries name a local integration module, class and options by resource. Only use trusted local configuration.

Ask the client to call Tossup's `acquire` with `{"targets":{"device":""}}`, use the native server, then call `release`. Specify multiple targets together. A null target reserves a quiet companion without authorizing native use. For a queue entry call `wait` again or cancel with `release`. Change a resource set by releasing it first. The server keeps queued requests until cancellation. The tray shows the queue and the board can cancel abandoned requests.

Every admitted call has a completion record. Missing completions and uncertain lifecycle results block reuse. Check the actual process, active commands, document and disk state before using Recover. Save any edits manually first. Recover clears the reservation and operation records. Elapsed time never proves a call finished.

## Factory

The factory starts paused. Set `running`, per-project `pool`, the reported usage threshold `usage` in percent, `default_model` and `models` in settings. A model entry can look like `"local-choice":{"agent":"codex","model":"MODEL_ID","effort":"medium","enabled":false}`. Enable only authorized accounts. The board tracks each reported usage window separately. When one reaches the threshold or reports a refusal, new work for that provider waits for a lower reading or the reported reset time. Reports without a reset time are ignored. Usage gating depends on client reports and does not guarantee a spending cap. Resuming the factory with enabled models can spend money.

Only an operator moves a task to Ready. Workers use separate Git branches and the same scheduler. A worker can leave notes, ask a question, request reconsideration of a denial, or submit committed changes. Resume supplies the operator's answer to the existing conversation. Merge verifies the reviewed tip and fast-forwards the clean primary checkout. Send diverged work back for integration. Discard removes a clean task worktree and keeps its branch and commits. It refuses uncommitted and ignored files. Nothing pushes automatically.

The board uses the previous MIT-licensed Tossup frontend. After changing `web/`, run `bun test web` and `bun web/build.ts` to regenerate `tossup/board.html`. The packaged app needs no JavaScript build tools.

Use `python -m pytest tests` inside the virtual environment with pytest installed.
