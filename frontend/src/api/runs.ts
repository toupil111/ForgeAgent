import { authenticatedFetch, mutationHeaders } from "./auth";

/** Run 的同源 API 契约；Cookie 同时覆盖 EventSource 和文件下载。 */
export type RunStatus = "queued" | "running" | "waiting_approval" | "completed" | "rejected" | "failed" | "cancelled";
export type RunModelChoice = "demo" | "deepseek-flash" | "deepseek-v4-pro";

export interface RunModelOption {
  id: RunModelChoice;
  label: string;
  external: boolean;
  disclosure: string | null;
}

export interface RunModelOptions { options: RunModelOption[] }

export interface RunModelBinding {
  model_provider: string | null;
  model_name: string | null;
  prompt_version: string | null;
}

export type ApprovalDecision = "approved" | "rejected";

export interface ApprovalDetail {
  status: "pending" | ApprovalDecision | "cancelled";
  actor: string | null;
  comment: string | null;
  decided_at: string | null;
}

export interface RunStep {
  sequence: number;
  kind: string;
  status: string;
  payload: Record<string, unknown>;
  created_at: string;
}

export interface RunDetail extends RunModelBinding {
  id: string;
  session_id?: string | null;
  turn_index?: number | null;
  prompt: string;
  status: RunStatus;
  result: string | null;
  created_at: string;
  updated_at: string;
  steps: RunStep[];
  approval?: ApprovalDetail | null;
}

export interface RunEvent {
  id: number;
  kind: string;
  payload: Record<string, unknown>;
  created_at: string;
}

export interface RunEventHistory {
  items: RunEvent[];
  next_after_id: number | null;
}

export interface RunAuditEvent {
  id: number;
  run_id: string;
  action: string;
  actor: string | null;
  details: Record<string, unknown>;
  created_at: string;
}

export interface RunAuditPage {
  items: RunAuditEvent[];
  next_before_id: number | null;
}

export interface CreatedRun {
  id: string;
  status: RunStatus;
}

export interface CancelledRun {
  cancelled: boolean;
  status: RunStatus;
}

export interface SubmittedApproval {
  accepted: boolean;
  status: RunStatus;
  decision: ApprovalDecision;
}

export class RunApiError extends Error {
  constructor(public readonly status: number) {
    super(`Run API returned ${status}`);
  }
}

async function readJson<T>(response: Response): Promise<T> {
  if (!response.ok) {
    throw new RunApiError(response.status);
  }
  return (await response.json()) as T;
}

/** 列出当前部署允许选择的模型；选项中不包含密钥或提供方端点。 */
export async function getRunModelOptions(signal?: AbortSignal): Promise<RunModelOptions> {
  const response = await authenticatedFetch("/api/runs/model-options", { signal });
  return readJson<RunModelOptions>(response);
}

export async function createRun(
  prompt: string,
  model: RunModelChoice = "demo",
  signal?: AbortSignal,
): Promise<CreatedRun> {
  const response = await authenticatedFetch("/api/runs", {
    method: "POST",
    headers: { "Content-Type": "application/json", ...mutationHeaders() },
    body: JSON.stringify({ prompt, model }),
    signal,
  });
  return readJson<CreatedRun>(response);
}

export async function getRun(runId: string, signal?: AbortSignal): Promise<RunDetail> {
  const response = await authenticatedFetch(`/api/runs/${encodeURIComponent(runId)}`, { signal });
  return readJson<RunDetail>(response);
}

/** 审计按事件 ID 倒序读取；下载后可重新查询服务端追加的记录。 */
export async function getRunAudit(
  runId: string,
  beforeId?: number,
  signal?: AbortSignal,
): Promise<RunAuditPage> {
  const query = new URLSearchParams({ limit: "20" });
  if (beforeId !== undefined) query.set("before_id", String(beforeId));
  const response = await authenticatedFetch(`/api/runs/${encodeURIComponent(runId)}/audit?${query}`, { signal });
  return readJson<RunAuditPage>(response);
}

/** 历史事件来自 PostgreSQL，可在打开旧 Run 时重建执行时间线。 */
export async function getRunEventHistory(
  runId: string,
  afterId = 0,
  signal?: AbortSignal,
): Promise<RunEventHistory> {
  const params = new URLSearchParams({ after_id: String(afterId) });
  const response = await authenticatedFetch(`/api/runs/${encodeURIComponent(runId)}/events/history?${params}`, { signal });
  return readJson<RunEventHistory>(response);
}

export async function cancelRun(runId: string): Promise<CancelledRun> {
  const response = await authenticatedFetch(`/api/runs/${encodeURIComponent(runId)}/cancel`, {
    method: "POST", headers: mutationHeaders(),
  });
  return readJson<CancelledRun>(response);
}

/** 服务端负责审核状态迁移；前端只提交本地演示中的显式决定。 */
export async function submitApproval(
  runId: string,
  decision: ApprovalDecision,
): Promise<SubmittedApproval> {
  const response = await authenticatedFetch(`/api/runs/${encodeURIComponent(runId)}/approval`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...mutationHeaders() },
    body: JSON.stringify({ decision }),
  });
  return readJson<SubmittedApproval>(response);
}

export function runEventsUrl(runId: string): string {
  return `/api/runs/${encodeURIComponent(runId)}/events`;
}

/** Excel 由服务端根据这个 Run 保存的分析步骤生成，页面不拼装报表内容。 */
export function runReportUrl(runId: string): string {
  return `/api/runs/${encodeURIComponent(runId)}/report.xlsx`;
}

/** 通过认证请求取得文件，让下载时的 401 也能清除过期的工作台。 */
export async function downloadRunReport(runId: string): Promise<void> {
  const response = await authenticatedFetch(runReportUrl(runId), { cache: "no-store" });
  if (!response.ok) throw new RunApiError(response.status);

  const excelType = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet";
  if (response.headers.get("Content-Type")?.split(";")[0] !== excelType) {
    throw new Error("Invalid Excel response");
  }
  const contentDisposition = response.headers.get("Content-Disposition") ?? "";
  const serverFilename = /(?:^|;)\s*filename="([A-Za-z0-9._-]+\.xlsx)"(?:;|$)/i.exec(contentDisposition)?.[1];
  const filename = serverFilename ?? `forgeagent-analysis-${runId.replace(/[^A-Za-z0-9_-]/g, "_")}.xlsx`;
  const blobUrl = URL.createObjectURL(await response.blob());
  const link = document.createElement("a");
  link.href = blobUrl;
  link.download = filename;
  try {
    document.body.appendChild(link);
    link.click();
  } finally {
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(blobUrl), 0);
  }
}
