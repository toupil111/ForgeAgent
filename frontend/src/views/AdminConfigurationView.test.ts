import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, expect, test, vi } from "vitest";
import AdminConfigurationView from "./AdminConfigurationView.vue";

const response = (body: unknown, status = 200) => ({
  ok: status >= 200 && status < 300,
  status,
  json: async () => body,
}) as Response;

const agentId = "00000000-0000-0000-0000-000000000001";
const versionId = "00000000-0000-0000-0000-000000000002";
const promptId = "00000000-0000-0000-0000-000000000003";
const toolId = "00000000-0000-0000-0000-000000000004";
const workflowId = "00000000-0000-0000-0000-000000000005";
const policyId = "00000000-0000-0000-0000-000000000006";

function fixtureFetch(options: { publishConflict?: boolean } = {}) {
  let status = "draft";
  let agentReads = 0;
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    if (url === "/api/agent-configs") return response({ items: [
      { id: agentId, slug: "production-agent", name: "生产分析 Agent", created_at: "2026-12-02T00:00:00Z" },
    ] });
    if (url === `/api/agent-configs/${agentId}`) {
      agentReads += 1;
      return response({
        id: agentId, slug: "production-agent", name: "生产分析 Agent", created_at: "2026-12-02T00:00:00Z",
        prompts: [{ id: promptId, revision: 1, kind: "demo_rules", content: "", created_at: "2026-12-02T00:00:00Z" }],
        versions: [{
          id: versionId, revision: 1, model_provider: "demo", model_name: "manufacturing-demo",
          prompt_version_id: promptId, tool_policy: "configured", governance_policy: "configured",
          status, published_at: status === "published" ? "2026-12-02T00:00:01Z" : null,
          created_at: "2026-12-02T00:00:00Z",
          tools: [{ id: toolId, adapter_key: "echo", revision: 0, timeout_seconds: 1, status: "published" }],
          governance: { workflow_version_id: workflowId, adapter_key: "manufacturing_approval_v1", workflow_revision: 0, policy_version_id: policyId, policy_key: "manufacturing_standard_v1", policy_revision: 0 },
        }],
      });
    }
    if (url === "/api/tool-configs/adapters") return response({ items: [
      { adapter_key: "echo", description: "Echo", default_timeout_seconds: 1, max_timeout_seconds: 10, read_only: true },
    ] });
    if (url === "/api/tool-configs/versions") return response({ items: [
      { id: toolId, tenant_id: "tenant-1", adapter_key: "echo", description: "Echo", arguments_schema: {}, revision: 0, timeout_seconds: 1, status: "published", published_at: "2026-12-02T00:00:00Z", created_at: "2026-12-02T00:00:00Z" },
    ] });
    if (url === "/api/governance-configs/catalog") return response({
      workflows: [{ adapter_key: "manufacturing_approval_v1", name: "制造分析人工审批", description: "审批", definition: {} }],
      policies: [{ policy_key: "manufacturing_standard_v1", name: "标准制造审批", description: "标准", rules: {} }],
    });
    if (url === "/api/governance-configs/workflow-versions") return response({ items: [
      { id: workflowId, adapter_key: "manufacturing_approval_v1", name: "制造分析人工审批", description: "审批", definition: {}, revision: 0, status: "published", published_at: "2026-12-02T00:00:00Z", created_at: "2026-12-02T00:00:00Z" },
    ] });
    if (url === "/api/governance-configs/policy-versions") return response({ items: [
      { id: policyId, policy_key: "manufacturing_standard_v1", name: "标准制造审批", description: "标准", rules: {}, revision: 0, status: "published", published_at: "2026-12-02T00:00:00Z", created_at: "2026-12-02T00:00:00Z" },
    ] });
    if (url === "/api/governance-configs/audit?limit=50") return response({ items: [] });
    if (url === "/api/runs/model-options") return response({ options: [
      { id: "demo", label: "规则演示模型", external: false, disclosure: null },
    ] });
    if (url === `/api/governance-configs/agents/${agentId}/versions/${versionId}` && init?.method === "PUT") {
      return response({ workflow: {}, policy: {} });
    }
    if (url === `/api/agent-configs/${agentId}/versions/${versionId}/publish` && init?.method === "POST") {
      if (options.publishConflict) return response({ detail: "conflict" }, 409);
      status = "published";
      return response({ id: versionId, status });
    }
    throw new Error(`Unexpected request: ${url}`);
  });
  return { fetchMock, agentReads: () => agentReads };
}

afterEach(() => vi.unstubAllGlobals());

test("binds and publishes an Agent draft then rereads server state", async () => {
  const { fetchMock, agentReads } = fixtureFetch();
  vi.stubGlobal("fetch", fetchMock);
  const wrapper = mount(AdminConfigurationView);
  await flushPromises();

  expect(wrapper.text()).toContain("Policy Intelligence Room".toUpperCase());
  expect(wrapper.text()).toContain("生产分析 Agent");
  const bind = wrapper.findAll("button").find((item) => item.text().includes("保存治理绑定"));
  expect(bind).toBeDefined();
  await bind!.trigger("click");
  await flushPromises();
  expect(fetchMock).toHaveBeenCalledWith(
    `/api/governance-configs/agents/${agentId}/versions/${versionId}`,
    expect.objectContaining({ method: "PUT" }),
  );
  expect(agentReads()).toBeGreaterThanOrEqual(2);

  const publish = wrapper.findAll("button").find((item) => item.text().includes("发布 V1"));
  await publish!.trigger("click");
  await flushPromises();
  expect(wrapper.text()).toContain("Agent 版本发布完成，已重新读取服务端状态");
  expect(wrapper.findAll("button").some((item) => item.text().includes("停用版本"))).toBe(true);
  expect(wrapper.findAll("button").some((item) => item.text().includes("发布 V1"))).toBe(false);
  wrapper.unmount();
});

test("keeps the loaded draft visible when publication returns 409", async () => {
  const { fetchMock } = fixtureFetch({ publishConflict: true });
  vi.stubGlobal("fetch", fetchMock);
  const wrapper = mount(AdminConfigurationView);
  await flushPromises();
  const publish = wrapper.findAll("button").find((item) => item.text().includes("发布 V1"));
  await publish!.trigger("click");
  await flushPromises();

  expect(wrapper.get(".room-state.error").text()).toContain("服务端版本状态已经变化");
  expect(wrapper.text()).toContain("V1 · manufacturing-demo");
  expect(wrapper.findAll("button").some((item) => item.text().includes("发布 V1"))).toBe(true);
  wrapper.unmount();
});
