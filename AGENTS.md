# AGENTS.md

Tossup coordinates access to apps that several coding agents share. Agents use each app's own tools. It is a Python app for Windows with a TypeScript board. Simplicity is a product requirement.

- Reservations and unfinished calls live in `tossup/core.py`. The command line, client hooks and MCP server live in `tossup/cli.py`
- Projects and file claims live in `tossup/projects.py`, tasks and merging in `tossup/board.py`, and the factory in `tossup/workers.py` and `tossup/acp.py`
- App integrations live in `integrations/`, one file per app. `examples/` has a small one to copy
- The board's server lives in `tossup/desktop.py` and the tray in `tossup/tray.py`
- The board's page lives in `web/` and is built into `tossup/board.html`. Do not edit `board.html` by hand
- Feature documentation lives in `spec/`, the design in `ARCHITECTURE.md`, and the integration interface in `INTEGRATIONS.md`
- `private/` is a separate local repository. Never stage it here

## Feature specifications

Each feature is documented in `spec/`. Use the relevant spec to answer behavior questions, and add a matching Markdown file there when you add a new feature.

After changing code, update the relevant spec in the same commit if behavior, defaults, options, dependencies, or UI details no longer match. For broader audits, use `git log` to spot stale specs, then verify against the code before editing.

Keep specs short and plain. Describe what Tossup does, not how the code does it. Explain each thing in one file and link to it from the others, such as `[Recovery](recovery.md)`.

Update `SETUP.md` when the steps for users change. Keep `README.md` very short.

## Rules

- Read `ARCHITECTURE.md` before changing behavior. Ask before changing the architecture, dropping functionality or materially changing how people work. Make routine engineering decisions independently
- Reuse native capabilities and existing libraries. Solve the current workflow with the smallest understandable change. Remove code when the app already does the work
- Require a concrete failing workflow before adding infrastructure, configuration or another abstraction
- Preserve direct native connections, user approvals and normal tool discovery. No duplicate catalogs, per-tool allowlists for ordinary work, mandatory proxies or generic invoke wrappers
- Keep app-specific code in `integrations/`, never in `tossup/`. Keep installation details, private findings and project data out of this repository
- Keep reference sources read-only. Work in this folder, in one session, without subagents

## Testing

Run these from the virtual environment. See `SETUP.md` to install what they need.

- Python and browser tests: `python -m pytest tests`
- Only the browser tests: `python -m pytest tests/test_page.py`
- Build the page after changing `web/`: `bun web/build.ts`
- Page unit tests: `bun test web`

GitHub runs all of these, setup and a check that `board.html` is up to date, on every pull request and push to `main`. Pushing a tag such as `v0.1.0` also drafts a release once they pass.

Test real workflows on disposable projects and isolated ports. Use fakes for contention and faults. Do not change live projects, services, hooks, agent settings or global Python. No paid calls or publishing. Installed hooks can run straight from this checkout, so test changes to them in a separate clone first.

## Committing

Review the diff for unnecessary complexity and lost behavior. Record verified results and gaps in the commit message. Passing unit tests alone does not qualify a release.
