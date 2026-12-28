# Usage Limits

Claude Code and Codex report how much of each usage window an account has
used. When any window reaches the `usage` percent in
[settings](settings.md#factory), or the provider refuses work, the
[factory](factory.md) starts nothing new for that provider. Running workers
continue. Work starts again after a lower reading or when the window resets.

Antigravity reports nothing, so its tasks are never held back.

Reports without a reset time are ignored. The tray's **Status** lists every
window.

This depends on what the clients report. It is not a spending cap.
