import { authenticatedFetch, mutationHeaders } from "./auth";
import type { RunModelChoice } from "./runs";

export type VersionStatus = "draft" | "published" | "disabled";

export interface AgentSummary {
  id: string;
  slug: string;
  name: string;
  created_at: string;
}

export interface PromptVersion {
  id: string;
  revision: number;
  kind: "demo_rules" | "system";
  content: string;
  created_at: string;
}

export interface ToolBinding {
  id: string;
  adapter_key: string;
  revision: number;
  timeout_seconds: number;
  status: VersionStatus;
}

export interface GovernanceBinding {
  workflow_version_id: string;
  adapter_key: string;
  workflow_revision: number;
  policy_version_id: string;
  policy_key: string;
  policy_revision: number;
}

export interface AgentVersion {
  id: string;
  revision: number;
  model_provider: string;
  model_name: string;
  prompt_version_id: string;
  tool_policy: "legacy" | "configured";
  governance_policy: "legacy" | "configured";
  status: VersionStatus;
  published_at: string | null;
  created_at: string;
  tools: ToolBinding[];
  governance: GovernanceBinding | null;
}

export interface AgentDetail extends AgentSummary {
  prompts: PromptVersion[];
  versions: AgentVersion[];
}

export interface ToolAdapter {
  adapter_key: string;
  description: string;
  default_timeout_seconds: number;
  max_timeout_seconds: number;
  read_only: boolean;
}

export interface ToolVersion extends ToolAdapter {
  id: string;
  revision: number;
  timeout_seconds: number;
  status: VersionStatus;
  published_at: string | null;
  created_at: string;
}

export interface WorkflowContract {
  adapter_key: "manufacturing_approval_v1";
  name: string;
  description: string;
  definition: Record<string, unknown>;
}

export interface PolicyContract {
  policy_key: "manufacturing_standard_v1" | "manufacturing_admin_only_v1";
  name: string;
  description: string;
  rules: Record<string, unknown>;
}

export interface WorkflowVersion extends WorkflowContract {
  id: string;
  revision: number;
  status: VersionStatus;
  published_at: string | null;
  created_at: string;
}

export interface PolicyVersion extends PolicyContract {
  id: string;
  revision: number;
  status: VersionStatus;
  published_at: string | null;
  created_at: string;
}

export interface ConfigurationAuditEvent {
  id: number;
  actor: string;
  action: "published" | "disabled" | "governance_bound";
  entity_type: "workflow_version" | "policy_version" | "agent_version";
  entity_id: string;
  details: Record<string, unknown>;
  created_at: string;
}

export class ConfigurationApiError extends Error {
  constructor(public readonly status: number, public readonly detail: string) {
    super(`Configuration API returned ${status}: ${detail}`);
  }
}

async function readJson<T>(response: Response): Promise<T> {
  if (!response.ok) {
    let detail = "请求失败";
    try {
      const body = await response.json() as { detail?: unknown };
      if (typeof body.detail === "string") detail = body.detail;
    } catch { /* 错误正文可能不是 JSON。 */ }
    throw new ConfigurationApiError(response.status, detail);
  }
  return await response.json() as T;
}

async function get<T>(path: string): Promise<T> {
  return readJson<T>(await authenticatedFetch(path, { cache: "no-store" }));
}

async function mutate<T>(path: string, method: "POST" | "PUT", body?: unknown): Promise<T> {
  return readJson<T>(await authenticatedFetch(path, {
    method,
    headers: {
      ...(body === undefined ? {} : { "Content-Type": "application/json" }),
      ...mutationHeaders(),
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  }));
}

const id = encodeURIComponent;

export async function listAgents(): Promise<AgentSummary[]> {
  return (await get<{ items: AgentSummary[] }>("/api/agent-configs")).items;
}
export async function getAgent(agentId: string): Promise<AgentDetail> {
  return get<AgentDetail>(`/api/agent-configs/${id(agentId)}`);
}
export async function createAgent(slug: string, name: string): Promise<AgentSummary> {
  return mutate<AgentSummary>("/api/agent-configs", "POST", { slug, name });
}
export async function createPrompt(
  agentId: string,
  kind: "demo_rules" | "system",
  content: string,
): Promise<PromptVersion> {
  return mutate<PromptVersion>(`/api/agent-configs/${id(agentId)}/prompts`, "POST", { kind, content });
}
export async function createAgentVersion(
  agentId: string,
  model: RunModelChoice,
  promptVersionId: string,
): Promise<AgentVersion> {
  return mutate<AgentVersion>(`/api/agent-configs/${id(agentId)}/versions`, "POST", {
    model, prompt_version_id: promptVersionId,
  });
}
export async function publishAgentVersion(agentId: string, versionId: string): Promise<AgentVersion> {
  return mutate<AgentVersion>(`/api/agent-configs/${id(agentId)}/versions/${id(versionId)}/publish`, "POST");
}
export async function disableAgentVersion(agentId: string, versionId: string): Promise<AgentVersion> {
  return mutate<AgentVersion>(`/api/agent-configs/${id(agentId)}/versions/${id(versionId)}/disable`, "POST");
}
export async function replaceAgentTools(
  agentId: string,
  versionId: string,
  toolVersionIds: string[],
): Promise<ToolVersion[]> {
  const result = await mutate<{ items: ToolVersion[] }>(
    `/api/agent-configs/${id(agentId)}/versions/${id(versionId)}/tools`,
    "PUT",
    { tool_version_ids: toolVersionIds },
  );
  return result.items;
}

export async function listToolAdapters(): Promise<ToolAdapter[]> {
  return (await get<{ items: ToolAdapter[] }>("/api/tool-configs/adapters")).items;
}
export async function listToolVersions(): Promise<ToolVersion[]> {
  return (await get<{ items: ToolVersion[] }>("/api/tool-configs/versions")).items;
}
export async function createToolVersion(adapterKey: string, timeoutSeconds: number): Promise<ToolVersion> {
  return mutate<ToolVersion>("/api/tool-configs/versions", "POST", {
    adapter_key: adapterKey, timeout_seconds: timeoutSeconds,
  });
}
export async function transitionToolVersion(versionId: string, action: "publish" | "disable"): Promise<ToolVersion> {
  return mutate<ToolVersion>(`/api/tool-configs/versions/${id(versionId)}/${action}`, "POST");
}

export async function getGovernanceCatalog(): Promise<{
  workflows: WorkflowContract[];
  policies: PolicyContract[];
}> {
  return get("/api/governance-configs/catalog");
}
export async function listWorkflowVersions(): Promise<WorkflowVersion[]> {
  return (await get<{ items: WorkflowVersion[] }>("/api/governance-configs/workflow-versions")).items;
}
export async function createWorkflowVersion(adapterKey: string): Promise<WorkflowVersion> {
  return mutate<WorkflowVersion>("/api/governance-configs/workflow-versions", "POST", { adapter_key: adapterKey });
}
export async function transitionWorkflowVersion(versionId: string, action: "publish" | "disable"): Promise<WorkflowVersion> {
  return mutate<WorkflowVersion>(`/api/governance-configs/workflow-versions/${id(versionId)}/${action}`, "POST");
}
export async function listPolicyVersions(): Promise<PolicyVersion[]> {
  return (await get<{ items: PolicyVersion[] }>("/api/governance-configs/policy-versions")).items;
}
export async function createPolicyVersion(policyKey: string): Promise<PolicyVersion> {
  return mutate<PolicyVersion>("/api/governance-configs/policy-versions", "POST", { policy_key: policyKey });
}
export async function transitionPolicyVersion(versionId: string, action: "publish" | "disable"): Promise<PolicyVersion> {
  return mutate<PolicyVersion>(`/api/governance-configs/policy-versions/${id(versionId)}/${action}`, "POST");
}
export async function replaceAgentGovernance(
  agentId: string,
  versionId: string,
  workflowVersionId: string,
  policyVersionId: string,
): Promise<unknown> {
  return mutate(`/api/governance-configs/agents/${id(agentId)}/versions/${id(versionId)}`, "PUT", {
    workflow_version_id: workflowVersionId,
    policy_version_id: policyVersionId,
  });
}
export async function listConfigurationAudit(): Promise<ConfigurationAuditEvent[]> {
  return (await get<{ items: ConfigurationAuditEvent[] }>("/api/governance-configs/audit?limit=50")).items;
}
