import type { Snapshot, FactoryTask, LogEntry, Recording } from "./board";

const observed = new Map<string, number>();

export function snapshot(data, viewing: number | null, history): Snapshot {
  const factory_tasks: Record<string, FactoryTask> = {};
  const names = new Map<string,{label:string,agent:string}>(data.models.map((m) => [m.id, m]));
  const tasks = data.tasks.map((t) => {
    const summary = data.summaries[t.id] ?? {};
    const approvals = data.permissions
      .filter((p) => p.task === t.id)
      .map((p) => {
        const req = JSON.parse(p.request),
          action = req.original ?? req;
        return {
          id: p.id,
          tool: action.tool || action.method,
          words: JSON.stringify(action),
          input: JSON.stringify(action, null, 2),
          insisted: req.appeal ?? null,
          your_reason: p.denial,
          asked_at: 0,
        };
      });
    const log: LogEntry[] = [],
      recordings: Recording[] = [];
    if (t.id === viewing) {
      for (const h of history) {
        const attachment =
          h.author === "attachment" ? JSON.parse(h.body) : null;
        const file = attachment && {
          name: attachment.name,
          path: String(h.id),
          folder: "",
          openable: true,
        };
        if (file && /\.(mp4|mov|webm)$/i.test(file.name)) {
          recordings.push({
            name: file.name,
            state: "saved",
            seconds: null,
            started: h.at,
            video: file,
            marks: (attachment.marks ?? []).map((line) => {
              const [, seconds, text] = /^(\d+(?:\.\d+)?)\s+(.*)$/.exec(
                line,
              ) ?? ["", 0, line];
              return { seconds: Number(seconds), text };
            }),
          });
        } else
          log.push({
            id: h.id,
            task_id: t.id,
            at: h.at,
            kind: h.author,
            by: h.author,
            text: file ? "Attachment" : h.body,
            files: file ? [file] : [],
          });
      }
    } else if (summary.report)
      log.push({
        id: 0,
        task_id: t.id,
        at: summary.changed,
        kind: "report",
        by: "worker",
        text: summary.report,
        files: [],
      });
    const started = summary.started || summary.changed || 0;
    factory_tasks[t.id] = {
      log,
      recordings,
      approvals,
      insists: approvals.filter((p) => p.insisted).length,
      discarding: null,
      run: t.run
        ? {
            activity: approvals.length ? "awaiting approval" : "working",
            detail: "",
            started,
            since: started,
            stopping: false,
          }
        : null,
    };
    const model = names.get(t.model);
    return {
      ...t,
      column: approvals.length ? "Needs you" : t.stage,
      worktree: t.tree,
      model_choice: t.model,
      model: model?.label ?? t.model,
      agent: model?.agent ?? "",
      made_by: summary.creator ?? "imported",
      made_at: summary.created || 0,
      changed_at: summary.changed || 0,
      cost_usd: t.cost,
      overage_usd: 0,
      queued: false,
      taken_at: summary.started || 0,
      question:
        t.stage === "Needs you"
          ? summary.report?.replace(/^Needs you /, "") ||
            "What should I do next?"
          : "",
      rejected:
        t.stage === "Backlog" && summary.report?.startsWith("Backlog ")
          ? summary.report.slice(8)
          : "",
    };
  });
  const resources = Object.fromEntries(
    Object.values<string>(data.servers).map((name) => [name, ""]),
  );
  const running = [],
    waiting = [];
  const visible = new Set<string>();
  for (const r of data.queue) {
    const names = Object.keys(r.targets);
    const key = JSON.stringify([r.session, r.phase, r.root]);
    visible.add(key);
    if (!observed.has(key)) observed.set(key, Date.now() / 1000);
    const queued = r.phase === "queued";
    if (!queued)
      for (const name of names)
        resources[name] =
          r.root.split(/[\\/]/).pop() + " · " + r.session.slice(0, 8);
    (queued ? waiting : running).push({
      what: names.join(", ") || r.session,
      step: r.reason || r.phase,
      since: observed.get(key),
    });
  }
  for (const key of observed.keys())
    if (!visible.has(key)) observed.delete(key);
  return {
    columns: data.columns,
    users_columns: ["Ready", "Backlog"],
    tasks,
    factory_tasks,
    projects: data.projects.map((p) => p.name),
    models: [{ id: "", label: "Default" }, ...data.models],
    strip: {
      resources,
      running,
      waiting,
      helper: "Tossup",
      managed: true,
      stopped_because: null,
      stopped_checkouts: [],
      merging: null,
    },
    factory: {
      running: tasks.filter((t) => t.run).length,
      most: data.capacity,
      held: tasks.filter((t) => t.tree && t.stage !== "Done").length,
      pool: data.pool * data.projects.filter((p) => !p.archived).length,
      model: data.paused ? "paused" : data.default || "enabled",
      usage_limit: data.threshold,
      unclean: [],
      usage: Object.fromEntries(
        data.usage.map((u) => [
          u.provider + " " + u.name,
          {
            resets_at: u.reset,
            utilization: u.percent == null ? null : u.percent / 100,
          },
        ]),
      ),
      waiting_because: null,
    },
  };
}
