import { authenticatedFetch, mutationHeaders } from "./auth";

export interface Budget {
  monthly_token_limit: number | null; monthly_cost_microusd_limit: number | null;
  used_tokens: number; used_cost_microusd: number; calls: number;
}
export interface Retention { audit_min_days: number; report_retention_days: number; legal_hold: boolean; }
export interface AuditEvent { id: number; action: string; actor: string | null; resource_type: string; resource_id: string; created_at: string; event_hash: string; }
export interface AuditPage { items: AuditEvent[]; next_before_id: number | null; chain_valid: boolean; }

async function checked<T>(response: Response): Promise<T> {
  if (!response.ok) throw new Error(`Governance API returned ${response.status}`);
  return await response.json() as T;
}
export async function getBudget(): Promise<Budget> { return checked(await authenticatedFetch("/api/governance/budget")); }
export async function putBudget(value: Pick<Budget, "monthly_token_limit" | "monthly_cost_microusd_limit">): Promise<Budget> {
  return checked(await authenticatedFetch("/api/governance/budget", { method: "PUT", headers: { "Content-Type": "application/json", ...mutationHeaders() }, body: JSON.stringify(value) }));
}
export async function getRetention(): Promise<Retention> { return checked(await authenticatedFetch("/api/governance/retention")); }
export async function putRetention(value: Retention): Promise<Retention> {
  return checked(await authenticatedFetch("/api/governance/retention", { method: "PUT", headers: { "Content-Type": "application/json", ...mutationHeaders() }, body: JSON.stringify(value) }));
}
export async function getAudit(): Promise<AuditPage> { return checked(await authenticatedFetch("/api/governance/audit")); }
