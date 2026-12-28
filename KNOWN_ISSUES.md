# Known issues

## Limits

- Windows only.
- Only Blender is opened and saved for you. With any other app, Tossup decides whose turn it is, and you or the agent open and save it. [Write an integration](INTEGRATIONS.md) to automate that.
- Tossup trusts your agents. It stops mistakes, not a program determined to get around it.
- If a client skips its hooks, nothing is guarded.
- Rejecting a Claude or Antigravity call in a way that stops the turn looks like an interruption, so it needs [Recover](SETUP.md#when-an-app-is-stuck).
- Closing Antigravity does not release its apps. Have the agent release them, or do it from the tray.
- A client that crashes keeps its reservation until you release or recover it.
- The usage limit relies on what each client reports. It is not a spending cap. Antigravity reports nothing, so the factory can't stop near its limit.
- Discard lists ignored folders by name, not the files inside.
- Backlog sections can't be reordered.

## Bugs

- In windows under 1000 pixels wide, Tab can reach the page behind an open panel.
- Under 700 pixels, going offline changes the width of the header buttons.

## Not yet proven

- The Claude, Codex and Antigravity desktop apps through a full reserve, use and release
- Factory workers on real tasks, including account limits and recordings
- Commits by Claude workers
- Antigravity with subagents, or in its IDE
- The Godot, Inkscape and Minecraft servers in [Setup](SETUP.md#other-apps). Any app with an MCP server should work the same way
- Blender from the Microsoft Store
- Server names with spaces, dots or colons in a live client
- The board on a physical phone
