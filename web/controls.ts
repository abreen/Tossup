export function controls(state, call, act) {
  const dialog = document.querySelector<HTMLDialogElement>("#controls")!;
  const body = document.getElementById("operations")!;
  document.getElementById("dismiss")!.onclick = () => dialog.close();
  document.getElementById("manage")!.onclick = () => {
    draw();
    dialog.showModal();
  };
  function draw() {
    const data = state();
    if (!data) return;
    body.replaceChildren();
    function line(text, tag = "div") {
      const row = document.createElement(tag);
      const label = document.createElement("span");
      label.textContent = text;
      label.className = "grow";
      row.append(label);
      body.append(row);
      return row;
    }
    function button(row, title, action) {
      const btn = document.createElement("button");
      btn.textContent = title;
      btn.onclick = () => act(title, action);
      row.append(btn);
    }
    const factory = line(
      data.paused ? "Factory paused" : "Factory running",
      "h3",
    );
    button(factory, data.paused ? "Resume" : "Pause", () =>
      call("Pause", { paused: !data.paused }),
    );
    for (const u of data.usage)
      line(
        [
          u.provider,
          u.name,
          u.refused ? "refused" : u.percent + "%",
          u.blocked ? "waiting" : "",
          "resets " + new Date(u.reset * 1000).toLocaleString(),
        ].join(" "),
      );
    const resources = line("Resources", "h3");
    button(resources, "Reserve", async () => {
      const root = prompt(
        "Worktree",
        data.projects.find((p) => !p.archived)?.root ?? "",
      );
      if (!root) return;
      const name = prompt(
        "Resource (" + Object.values(data.servers).join(", ") + ")",
      );
      if (!name) return;
      const target = prompt("Relative target", "");
      if (target === null) return;
      const pid = prompt("Process ID to adopt, or leave empty", "");
      if (pid === null) return;
      const result = await call("Reserve", {
        root,
        targets: { [name]: target },
        pid: pid ? Number(pid) : null,
      });
      if (!["owned", "queued"].includes(result)) alert(result);
    });
    if (!data.queue.length) line("No reservations");
    for (const r of data.queue) {
      const session = r.session;
      const row = line(
        [
          r.phase,
          session,
          r.root,
          JSON.stringify(r.targets),
          r.active + " calls",
          r.reason,
        ]
          .filter(Boolean)
          .join(" · "),
      );
      if (r.phase === "queued")
        button(row, "Cancel", () =>
          call("Cancel", { session, ticket: r.ticket }),
        );
      if (r.phase === "owned")
        button(row, "Release", () =>
          call("Release", { session, ticket: r.ticket }),
        );
      if (session === "operator" || session.startsWith("operator:")) {
        if (r.phase === "queued" && session === "operator")
          button(row, "Try now", () =>
            call("Reserve", { root: r.root, targets: r.targets }),
          );
        if (r.phase === "owned")
          for (const name of data.closable)
            if (r.targets[name] != null)
              button(row, "Save and close " + name, () =>
                call("Close", { name, session, ticket: r.ticket }),
              );
      }
      button(row, "Recover", async () => {
        if (
          confirm(
            "Have you checked the process, saved edits and confirmed no work remains in flight?",
          )
        )
          await call("Recover", { session, ticket: r.ticket });
      });
    }
    const projects = line("Projects", "h3");
    button(projects, "Register", async () => {
      const name = prompt("Project name");
      if (!name) return;
      const root = prompt("Primary worktree");
      if (!root) return;
      const ext = prompt("Claimable extensions, comma separated", "");
      if (ext !== null)
        await call("Register", {
          name,
          root,
          extensions: ext
            .split(",")
            .map((x) => x.trim())
            .filter(Boolean),
        });
    });
    for (const p of data.projects) {
      button(
        line(p.name + " · " + p.root),
        p.archived ? "Restore" : "Archive",
        () => call("Archive", { name: p.name, archived: !p.archived }),
      );
    }
  }
  return draw;
}
