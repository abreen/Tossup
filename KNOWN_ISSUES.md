# Known issues

## Limits

- Windows only.
- No Godot or Blender integration is included. Tossup decides whose turn it is, and you or the agent open and save the app. [Write one](INTEGRATIONS.md) to automate that.
- Tossup trusts your agents. It stops mistakes, not a program determined to get around it.
- If a client skips its hooks, nothing is guarded.
- Rejecting a Claude call in a way that stops the turn looks like an interruption, so it needs [Recover](SETUP.md#when-an-app-is-stuck).
- A client that crashes keeps its reservation until you release or recover it.
- The usage limit relies on what each client reports. It is not a spending cap.
- Discard lists ignored folders by name, not the files inside.
- Backlog sections can't be reordered.

## Bugs

- When you deny a Codex or Antigravity worker's request, the agent doesn't see your reason.
- In windows under 1000 pixels wide, Tab can reach the page behind an open panel.
- Under 700 pixels, going offline changes the width of the header buttons.

## Not yet proven

- The Claude and Codex desktop apps through a full reserve, use and release
- Factory workers on real tasks, including account limits and recordings
- Commits by Claude workers
- Antigravity
- Godot. Any app with an MCP server should work the same way
- Server names with spaces, dots or colons in a live client
- The board on a physical phone
