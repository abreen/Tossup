# Profile

A profile is the folder that holds everything Tossup stores: `settings.json`,
the database, attachments, worker logs and the settings of Antigravity workers. It is `.tossup` in the user's
folder, or the folder in `TOSSUP_HOME`. Profiles share nothing with each other.

Setup creates a virtual environment in the checkout, a profile with no shared
apps, and a Start menu entry. It keeps an existing profile. `startup.ps1` adds
or removes an entry that starts Tossup with Windows. Both entries point to the
checkout, so it has to stay where it is.

A newer version of Tossup updates an existing database when it opens it. File
claims from versions that did not record the worktree's folder stay
[unverified](file-claims.md#unverified-claims) until the operator releases them.
