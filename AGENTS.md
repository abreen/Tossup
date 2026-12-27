# Working on Tossup

Read ARCHITECTURE.md before changing behavior. This is a clean implementation. Keep the old installation running and the reference sources read-only. Work in this folder, in one session, without subagents.

Tossup coordinates access. Agents use native application tools. Simplicity is a product requirement.

- Reuse native capabilities and existing libraries. Solve the current workflow with the smallest understandable change. Remove code when the application already does the work.
- Preserve direct native connections, user approvals and normal tool discovery. No duplicate catalogs, per-tool allowlists for ordinary work, mandatory proxies or generic invoke wrappers.
- Require a concrete failing workflow before adding infrastructure, configuration or another abstraction. Ask before changing the architecture, dropping functionality or materially changing how people work. Make routine engineering decisions independently.
- Keep application-specific code, installation details, private findings and project data outside the public repository. The private directory is an independent local repository. Never stage it here.
- Test real workflows on disposable projects and isolated ports. Use fakes for contention and faults. Do not change live projects, services, hooks, agent settings or global Python. No paid calls or publishing.
- Review the diff for unnecessary complexity and lost behavior before committing. Record verified results and gaps in the commit message. Passing unit tests alone does not qualify a release.
