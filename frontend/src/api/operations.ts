import { RunApiError, type RunStatus } from "./runs";
import { authenticatedFetch } from "./auth";

export type ApprovalFilter = "pending" | "approved" | "rejected" | "cancelled" | "all";
export type ApprovalStatus = Exclude<ApprovalFilter, "all">;

export interface ApprovalQueueItem {
  run_id: string;
  session_id: string | null;
  turn_index: number | null;
  prompt: string;
  status: RunStatus;
  approval_status: ApprovalStatus;
  actor: string | null;
  created_at: string;
  updated_at: string;
  decided_at: string | null;
}

export interface ReportItem {
  run_id: string;
  session_id: string | null;
  turn_index: number | null;
  prompt: string;
  status: "completed";
  approval_status: ApprovalStatus | null;
  production_date: string;
  line_id: string | null;
  created_at: string;
  updated_at: string;
  download_url: string;
}

export interface OperationPage<T> {
  items: T[];
  next_cursor: string | null;
}

export interface AgentCatalogItem {
  id: string;
  name: string;
  description: string;
  model_mode: string;
  status: string;
}

export interface ToolCatalogItem {
  name: string;
  description: string;
  read_only: boolean;
  input_schema: Record<string, unknown>;
}

export interface OperationsCatalog {
  agents: AgentCatalogItem[];
  tools: ToolCatalogItem[];
}

async function readJson<T>(response: Response): Promise<T> {
  if (!response.ok) throw new RunApiError(response.status);
  return (await response.json()) as T;
}

/** 服务端先筛选再分页，避免只在当前页筛选时遗漏待审批 Run。 */
export async function listApprovals(
  status: ApprovalFilter,
  cursor?: string,
  signal?: AbortSignal,
): Promise<OperationPage<ApprovalQueueItem>> {
  const query = new URLSearchParams({ status, limit: "20" });
  if (cursor) query.set("cursor", cursor);
  return readJson<OperationPage<ApprovalQueueItem>>(
    await authenticatedFetch(`/api/operations/approvals?${query}`, { signal }),
  );
}

export async function listReports(cursor?: string, signal?: AbortSignal): Promise<OperationPage<ReportItem>> {
  const query = new URLSearchParams({ limit: "20" });
  if (cursor) query.set("cursor", cursor);
  return readJson<OperationPage<ReportItem>>(
    await authenticatedFetch(`/api/operations/reports?${query}`, { signal }),
  );
}

export async function getCatalog(signal?: AbortSignal): Promise<OperationsCatalog> {
  return readJson<OperationsCatalog>(await authenticatedFetch("/api/operations/catalog", { signal }));
}

/** 下载入口只接受本应用的 Run 报告路径。 */
export function safeReportUrl(item: ReportItem): string | null {
  const expected = `/api/runs/${encodeURIComponent(item.run_id)}/report.xlsx`;
  return item.download_url === expected ? expected : null;
}
