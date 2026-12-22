export interface Repository {
  id: string;
  name: string;
  source_url_or_path: string;
  default_branch: string;
  last_indexed_commit: string | null;
  languages: string[];
  build_systems: string[];
  status: string;
}

export interface RepoFile {
  file_path: string;
  language: string;
  line_count: number;
  is_test: boolean;
  symbol_count: number;
}

export interface TaskItem {
  id: string;
  repository_id: string;
  snapshot_id: string | null;
  title: string;
  description: string;
  target_branch: string;
  status: string;
  repair_attempts_used: number;
  max_repair_attempts: number;
  tokens_used: number;
  max_tokens_budget: number;
  cost_usd: number;
  max_cost_usd: number;
  latency_ms: number;
  human_approved: boolean;
  error_message: string | null;
  created_at: string;
  updated_at: string;
}

export interface PlanDetail {
  id: string;
  version: number;
  summary: string;
  steps: { step_number: number; title: string; description: string; target_file: string }[];
  target_files: string[];
  risks: string[];
  citations: { file_path: string; start_line: number; end_line: number }[];
  approved: boolean;
}

export interface TaskEventItem {
  id: string;
  from_state: string | null;
  to_state: string;
  message: string;
  created_at: string;
}

export interface QualityResultItem {
  gate: string;
  status: string;
  summary: string;
}

export interface ToolCallItem {
  id: string;
  tool_name: string;
  arguments: Record<string, unknown>;
  result_summary: string;
  status: string;
  latency_ms: number;
  created_at: string;
}

const API_BASE =
  (import.meta as unknown as { env?: Record<string, string> }).env?.VITE_API_BASE_URL ||
  "http://localhost:8010/api/v1";

class ApiClient {
  private token: string = localStorage.getItem("codepilot_token") || "";

  setToken(token: string) {
    this.token = token;
    localStorage.setItem("codepilot_token", token);
  }

  getToken(): string {
    return this.token;
  }

  private async request<T>(path: string, init: RequestInit = {}): Promise<T> {
    const headers: Record<string, string> = {
      "Content-Type": "application/json",
      ...(init.headers as Record<string, string> | undefined),
    };
    if (this.token) {
      headers.Authorization = `Bearer ${this.token}`;
    }
    const res = await fetch(`${API_BASE}${path}`, { ...init, headers });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      const msg = data?.error?.message || data?.detail || `HTTP ${res.status}`;
      throw new Error(msg);
    }
    return data as T;
  }

  async issueDevToken(username: string, role: string = "developer"): Promise<string> {
    const res = await this.request<{ access_token: string }>("/auth/token", {
      method: "POST",
      body: JSON.stringify({ username, role }),
    });
    this.setToken(res.access_token);
    return res.access_token;
  }

  listRepositories(): Promise<{ items: Repository[]; total: number }> {
    return this.request("/repositories");
  }

  connectRepository(name: string, source_url_or_path: string, default_branch: string): Promise<Repository> {
    return this.request("/repositories", {
      method: "POST",
      body: JSON.stringify({ name, source_url_or_path, default_branch }),
    });
  }

  indexRepository(repoId: string): Promise<{ snapshot_id: string; commit_sha: string; file_count: number }> {
    return this.request(`/repositories/${repoId}/index`, { method: "POST" });
  }

  listRepoFiles(repoId: string): Promise<{ items: RepoFile[]; total: number; commit_sha: string | null }> {
    return this.request(`/repositories/${repoId}/files`);
  }

  listTasks(): Promise<{ items: TaskItem[]; total: number }> {
    return this.request("/tasks");
  }

  createTask(repository_id: string, title: string, description: string): Promise<{ task: TaskItem; plan: PlanDetail }> {
    return this.request("/tasks", {
      method: "POST",
      body: JSON.stringify({ repository_id, title, description }),
    });
  }

  getTask(taskId: string): Promise<{ task: TaskItem; plan: PlanDetail | null }> {
    return this.request(`/tasks/${taskId}`);
  }

  approvePlan(taskId: string): Promise<{ task_status: string }> {
    return this.request(`/tasks/${taskId}/plan/approve`, { method: "POST" });
  }

  executeTask(taskId: string): Promise<TaskItem> {
    return this.request(`/tasks/${taskId}/execute`, { method: "POST" });
  }

  approveTask(taskId: string): Promise<TaskItem> {
    return this.request(`/tasks/${taskId}/approve`, { method: "POST" });
  }

  cancelTask(taskId: string): Promise<TaskItem> {
    return this.request(`/tasks/${taskId}/cancel`, { method: "POST" });
  }

  getTaskDiff(taskId: string): Promise<{
    latest_patch: {
      patch_hash: string;
      unified_diff: string;
      files_changed: string[];
      lines_added: number;
      lines_removed: number;
      validation_status: string;
    } | null;
  }> {
    return this.request(`/tasks/${taskId}/diff`);
  }

  getTaskReport(taskId: string): Promise<{
    report: { summary: string; recommendation: string; markdown_body: string } | null;
    quality_results: QualityResultItem[];
  }> {
    return this.request(`/tasks/${taskId}/report`);
  }

  getTaskEvents(taskId: string): Promise<{ items: TaskEventItem[] }> {
    return this.request(`/tasks/${taskId}/events`);
  }

  getTaskToolCalls(taskId: string): Promise<{ items: ToolCallItem[] }> {
    return this.request(`/tasks/${taskId}/tool-calls`);
  }
}

export const api = new ApiClient();
