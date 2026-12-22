import React, { useEffect, useState } from "react";
import {
  api,
  PlanDetail,
  QualityResultItem,
  RepoFile,
  Repository,
  TaskEventItem,
  TaskItem,
  ToolCallItem,
} from "./api/client";

function DiffView({ diff }: { diff: string }) {
  return (
    <div className="diff-viewer">
      {diff.split("\n").map((line, i) => {
        let cls = "";
        if (line.startsWith("+") && !line.startsWith("+++")) cls = "diff-add";
        else if (line.startsWith("-") && !line.startsWith("---")) cls = "diff-del";
        else if (line.startsWith("@@") || line.startsWith("+++") || line.startsWith("---")) cls = "diff-hdr";
        return (
          <span key={i} className={cls}>
            {line || " "}
          </span>
        );
      })}
    </div>
  );
}

export function App() {
  const [tokenReady, setTokenReady] = useState<boolean>(Boolean(api.getToken()));
  const [username, setUsername] = useState("alice");
  const [repos, setRepos] = useState<Repository[]>([]);
  const [selectedRepoId, setSelectedRepoId] = useState<string>("");
  const [repoFiles, setRepoFiles] = useState<RepoFile[]>([]);
  const [tasks, setTasks] = useState<TaskItem[]>([]);
  const [selectedTaskId, setSelectedTaskId] = useState<string>("");

  const [taskDetail, setTaskDetail] = useState<{ task: TaskItem; plan: PlanDetail | null } | null>(null);
  const [diffText, setDiffText] = useState<string>("");
  const [qualityResults, setQualityResults] = useState<QualityResultItem[]>([]);
  const [reportMd, setReportMd] = useState<string>("");
  const [events, setEvents] = useState<TaskEventItem[]>([]);
  const [toolCalls, setToolCalls] = useState<ToolCallItem[]>([]);

  const [repoName, setRepoName] = useState("");
  const [repoSource, setRepoSource] = useState("");
  const [repoBranch, setRepoBranch] = useState("main");
  const [taskTitle, setTaskTitle] = useState("");
  const [taskDesc, setTaskDesc] = useState("");

  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [activeTab, setActiveTab] = useState<"overview" | "diff" | "quality" | "timeline" | "tools">("overview");

  async function refreshAll() {
    if (!api.getToken()) return;
    setLoading(true);
    setError(null);
    try {
      const [rRes, tRes] = await Promise.all([api.listRepositories(), api.listTasks()]);
      setRepos(rRes.items);
      setTasks(tRes.items);
      if (!selectedRepoId && rRes.items.length > 0) setSelectedRepoId(rRes.items[0].id);
      if (!selectedTaskId && tRes.items.length > 0) setSelectedTaskId(tRes.items[0].id);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load data");
    } finally {
      setLoading(false);
    }
  }

  async function loadTaskArtifacts(tid: string) {
    if (!tid) return;
    try {
      const [detail, diff, rep, ev, tc] = await Promise.all([
        api.getTask(tid),
        api.getTaskDiff(tid),
        api.getTaskReport(tid),
        api.getTaskEvents(tid),
        api.getTaskToolCalls(tid),
      ]);
      setTaskDetail(detail);
      setDiffText(diff.latest_patch?.unified_diff || "");
      setQualityResults(rep.quality_results || []);
      setReportMd(rep.report?.markdown_body || "");
      setEvents(ev.items || []);
      setToolCalls(tc.items || []);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load task details");
    }
  }

  useEffect(() => {
    if (tokenReady) void refreshAll();
  }, [tokenReady]);

  useEffect(() => {
    if (selectedRepoId) {
      api.listRepoFiles(selectedRepoId).then((r) => setRepoFiles(r.items)).catch(() => setRepoFiles([]));
    }
  }, [selectedRepoId]);

  useEffect(() => {
    if (selectedTaskId) void loadTaskArtifacts(selectedTaskId);
  }, [selectedTaskId]);

  async function handleLogin(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    try {
      await api.issueDevToken(username, "developer");
      setTokenReady(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Auth failed");
    }
  }

  async function handleConnectRepo(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    try {
      const created = await api.connectRepository(repoName, repoSource, repoBranch);
      setRepoName("");
      setRepoSource("");
      await refreshAll();
      setSelectedRepoId(created.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to connect repo");
    }
  }

  async function handleCreateTask(e: React.FormEvent) {
    e.preventDefault();
    if (!selectedRepoId) return;
    setLoading(true);
    setError(null);
    try {
      const res = await api.createTask(selectedRepoId, taskTitle, taskDesc);
      setTaskTitle("");
      setTaskDesc("");
      await refreshAll();
      setSelectedTaskId(res.task.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create task");
    } finally {
      setLoading(false);
    }
  }

  async function runAction(fn: () => Promise<unknown>) {
    setLoading(true);
    setError(null);
    try {
      await fn();
      await refreshAll();
      if (selectedTaskId) await loadTaskArtifacts(selectedTaskId);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Action failed");
    } finally {
      setLoading(false);
    }
  }

  if (!tokenReady) {
    return (
      <div style={{ maxWidth: 420, margin: "80px auto" }} className="card">
        <h2>CodePilot Sign In</h2>
        <p style={{ color: "var(--muted)" }}>Authenticate to manage repositories and engineering tasks.</p>
        {error && <div className="error-banner">{error}</div>}
        <form onSubmit={handleLogin}>
          <label>Username</label>
          <input value={username} onChange={(e) => setUsername(e.target.value)} required />
          <button type="submit">Issue Developer Token</button>
        </form>
      </div>
    );
  }

  const currentTask = taskDetail?.task;
  const currentPlan = taskDetail?.plan;

  return (
    <div className="layout">
      <aside className="sidebar">
        <div className="row" style={{ justifyContent: "space-between" }}>
          <strong>CodePilot</strong>
          <button
            className="secondary"
            onClick={() => {
              api.setToken("");
              setTokenReady(false);
            }}
          >
            Sign out
          </button>
        </div>

        <div className="card" style={{ marginBottom: 0 }}>
          <h4 style={{ marginTop: 0 }}>Connect Repository</h4>
          <form onSubmit={handleConnectRepo}>
            <input placeholder="Name" value={repoName} onChange={(e) => setRepoName(e.target.value)} required />
            <input
              placeholder="Local path or Git URL"
              value={repoSource}
              onChange={(e) => setRepoSource(e.target.value)}
              required
            />
            <input placeholder="Branch" value={repoBranch} onChange={(e) => setRepoBranch(e.target.value)} required />
            <button type="submit" disabled={loading}>
              Connect
            </button>
          </form>
        </div>

        <div>
          <h4>Repositories ({repos.length})</h4>
          {repos.length === 0 && <p style={{ color: "var(--muted)" }}>No repositories connected.</p>}
          {repos.map((r) => (
            <div
              key={r.id}
              className="card"
              style={{
                cursor: "pointer",
                borderColor: r.id === selectedRepoId ? "var(--accent)" : "var(--border)",
              }}
              onClick={() => setSelectedRepoId(r.id)}
            >
              <div className="row" style={{ justifyContent: "space-between" }}>
                <strong>{r.name}</strong>
                <span className="badge">{r.status}</span>
              </div>
              <small style={{ color: "var(--muted)" }}>
                {r.default_branch} • {r.languages.join(", ") || "unindexed"}
              </small>
              <div style={{ marginTop: 8 }}>
                <button
                  className="secondary"
                  onClick={(e) => {
                    e.stopPropagation();
                    void runAction(() => api.indexRepository(r.id));
                  }}
                >
                  Index Repo
                </button>
              </div>
            </div>
          ))}
        </div>

        <div>
          <h4>Indexed Files ({repoFiles.length})</h4>
          <div style={{ maxHeight: 220, overflowY: "auto", fontSize: 12 }}>
            {repoFiles.map((f) => (
              <div key={f.file_path} style={{ padding: "3px 0", color: "var(--muted)" }}>
                {f.file_path} ({f.language})
              </div>
            ))}
          </div>
        </div>
      </aside>

      <main className="main">
        {error && <div className="error-banner">{error}</div>}

        <div className="card">
          <h3 style={{ marginTop: 0 }}>Submit Engineering Task</h3>
          <form onSubmit={handleCreateTask}>
            <input
              placeholder="Task title (e.g. Implement login rate limiting)"
              value={taskTitle}
              onChange={(e) => setTaskTitle(e.target.value)}
              required
            />
            <textarea
              rows={3}
              placeholder="Task description & acceptance criteria..."
              value={taskDesc}
              onChange={(e) => setTaskDesc(e.target.value)}
              required
            />
            <button type="submit" disabled={loading || !selectedRepoId}>
              {loading ? "Working..." : "Submit & Generate Plan"}
            </button>
          </form>
        </div>

        <div className="row" style={{ marginBottom: 16 }}>
          <label style={{ fontWeight: 600 }}>Task History:</label>
          <select
            style={{ width: "auto", minWidth: 320 }}
            value={selectedTaskId}
            onChange={(e) => setSelectedTaskId(e.target.value)}
          >
            {tasks.length === 0 && <option value="">No tasks yet</option>}
            {tasks.map((t) => (
              <option key={t.id} value={t.id}>
                [{t.status}] {t.title}
              </option>
            ))}
          </select>
          <button className="secondary" onClick={() => void refreshAll()}>
            Refresh
          </button>
        </div>

        {currentTask && (
          <div className="card">
            <div className="row" style={{ justifyContent: "space-between" }}>
              <div>
                <h2 style={{ margin: 0 }}>{currentTask.title}</h2>
                <small style={{ color: "var(--muted)" }}>
                  Tokens: {currentTask.tokens_used}/{currentTask.max_tokens_budget} • Cost: $
                  {currentTask.cost_usd.toFixed(4)} • Repairs: {currentTask.repair_attempts_used}/
                  {currentTask.max_repair_attempts}
                </small>
              </div>
              <span className={`badge ${currentTask.status}`}>{currentTask.status}</span>
            </div>

            <div className="row" style={{ marginTop: 12 }}>
              {currentTask.status === "PLAN_READY" && (
                <button onClick={() => void runAction(() => api.approvePlan(currentTask.id))}>Approve Plan</button>
              )}
              {currentTask.status === "PLAN_APPROVED" && (
                <button onClick={() => void runAction(() => api.executeTask(currentTask.id))}>
                  Execute in Sandbox
                </button>
              )}
              {currentTask.status === "HUMAN_APPROVAL" && (
                <button onClick={() => void runAction(() => api.approveTask(currentTask.id))}>
                  Final Human Approval
                </button>
              )}
              {!["COMPLETED", "FAILED", "CANCELLED", "TIMED_OUT", "SECURITY_REJECTED"].includes(currentTask.status) && (
                <button className="danger" onClick={() => void runAction(() => api.cancelTask(currentTask.id))}>
                  Cancel
                </button>
              )}
            </div>

            <div className="row" style={{ marginTop: 16, borderBottom: "1px solid var(--border)", paddingBottom: 8 }}>
              {(["overview", "diff", "quality", "timeline", "tools"] as const).map((tab) => (
                <button
                  key={tab}
                  className={activeTab === tab ? "" : "secondary"}
                  onClick={() => setActiveTab(tab)}
                >
                  {tab.toUpperCase()}
                </button>
              ))}
            </div>

            {activeTab === "overview" && (
              <div style={{ marginTop: 12 }}>
                <p>{currentTask.description}</p>
                {currentPlan ? (
                  <div>
                    <h4>Plan v{currentPlan.version}</h4>
                    <p>{currentPlan.summary}</p>
                    <ul>
                      {currentPlan.steps.map((s) => (
                        <li key={s.step_number}>
                          <strong>{s.title}</strong> ({s.target_file}) — {s.description}
                        </li>
                      ))}
                    </ul>
                  </div>
                ) : (
                  <p style={{ color: "var(--muted)" }}>No plan generated yet.</p>
                )}
              </div>
            )}

            {activeTab === "diff" && (
              <div style={{ marginTop: 12 }}>
                {diffText ? <DiffView diff={diffText} /> : <p style={{ color: "var(--muted)" }}>No diff generated.</p>}
              </div>
            )}

            {activeTab === "quality" && (
              <div style={{ marginTop: 12 }}>
                {qualityResults.length === 0 ? (
                  <p style={{ color: "var(--muted)" }}>Quality gates have not run yet.</p>
                ) : (
                  qualityResults.map((q, idx) => (
                    <div key={idx} className="row" style={{ marginBottom: 8 }}>
                      <span className={`badge ${q.status}`}>{q.status}</span>
                      <strong>{q.gate}</strong>
                      <span style={{ color: "var(--muted)" }}>{q.summary}</span>
                    </div>
                  ))
                )}
                {reportMd && <pre className="diff-viewer">{reportMd}</pre>}
              </div>
            )}

            {activeTab === "timeline" && (
              <div style={{ marginTop: 12 }}>
                {events.map((ev) => (
                  <div key={ev.id} style={{ padding: "6px 0", borderBottom: "1px solid var(--border)" }}>
                    <span className={`badge ${ev.to_state}`}>{ev.to_state}</span>{" "}
                    <span>{ev.message}</span>{" "}
                    <small style={{ color: "var(--muted)" }}>{ev.created_at}</small>
                  </div>
                ))}
              </div>
            )}

            {activeTab === "tools" && (
              <div style={{ marginTop: 12 }}>
                {toolCalls.length === 0 ? (
                  <p style={{ color: "var(--muted)" }}>No tool calls recorded.</p>
                ) : (
                  toolCalls.map((tc) => (
                    <div key={tc.id} style={{ padding: "6px 0", borderBottom: "1px solid var(--border)" }}>
                      <strong>{tc.tool_name}</strong> ({tc.status}, {tc.latency_ms}ms) — {tc.result_summary}
                    </div>
                  ))
                )}
              </div>
            )}
          </div>
        )}
      </main>
    </div>
  );
}
