import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, expect, test, vi } from "vitest";
import { authPrincipal } from "../api/auth";
import KnowledgeView from "./KnowledgeView.vue";

function response(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

afterEach(() => {
  vi.unstubAllGlobals();
  authPrincipal.value = null;
});

test("uploads raw file bytes with CSRF and shows parsed chunks", async () => {
  authPrincipal.value = {
    user_id: "user-1", email: "admin@example.test", tenant_id: "tenant-1",
    tenant_name: "测试租户", role: "admin", csrf_token: "csrf-token", auth_method: "local",
  };
  let completed = false;
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (url === "/api/knowledge/tutorials") return response([]);
    if (url === "/api/knowledge/documents?limit=100") return response([{
      id: "doc-1", title: "安全规程", created_by: "user-1", created_at: "2026-12-03T00:00:00Z",
      updated_at: "2026-12-03T00:00:00Z", latest_version_id: completed ? "version-1" : null,
      version_number: completed ? 1 : null, original_filename: completed ? "sop.md" : null,
      status: completed ? "completed" : null, error_code: null, version_created_at: null,
    }]);
    if (url === "/api/knowledge/documents/doc-1") return response({
      id: "doc-1", title: "安全规程", created_by: "user-1", created_at: "2026-12-03T00:00:00Z",
      updated_at: "2026-12-03T00:00:00Z", versions: completed ? [{
        id: "version-1", version_number: 1, original_filename: "sop.md", extension: "md",
        media_type: "text/markdown", byte_size: 12, sha256: "a".repeat(64), status: "completed",
        parser: "utf8_text_v1", attempt_count: 1, error_code: null, created_by: "user-1",
        created_at: "2026-12-03T00:00:00Z", started_at: null, finished_at: null,
      }] : [],
    });
    if (url.includes("/versions?filename=sop.md") && init?.method === "POST") {
      expect(init.headers).toMatchObject({ "Content-Type": "text/markdown", "X-CSRF-Token": "csrf-token" });
      expect(init.body).toBeInstanceOf(File);
      completed = true;
      return response({ id: "version-1", status: "queued" }, 202);
    }
    if (url.endsWith("/versions/version-1/chunks")) return response([{
      ordinal: 0, content: "安全停机。", char_start: 0, char_end: 5,
      content_sha256: "b".repeat(64), locator: { kind: "characters", start: 0, end: 5 },
    }]);
    throw new Error(`Unexpected request: ${url}`);
  });
  vi.stubGlobal("fetch", fetchMock);
  const wrapper = mount(KnowledgeView, { props: { canManage: true } });
  await flushPromises();

  const input = wrapper.get("input[type='file']");
  Object.defineProperty(input.element, "files", { value: [new File(["安全停机。"], "sop.md", { type: "text/markdown" })] });
  await input.trigger("change");
  await wrapper.get(".upload-row button").trigger("click");
  await flushPromises();

  expect(wrapper.text()).toContain("解析完成");
  expect(wrapper.text()).toContain("安全停机。");
});

test("viewer sees documents without mutation controls", async () => {
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    if (url === "/api/knowledge/tutorials") return response([]);
    if (url.includes("?limit=100")) return response([]);
    throw new Error("unexpected");
  }));
  const wrapper = mount(KnowledgeView, { props: { canManage: false } });
  await flushPromises();
  expect(wrapper.find(".knowledge-create").exists()).toBe(false);
  expect(wrapper.text()).toContain("当前租户还没有知识文档");
});

test("viewer searches tenant evidence and sees traceable citation metadata", async () => {
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    if (url === "/api/knowledge/tutorials") return response([]);
    if (url === "/api/knowledge/documents?limit=100") return response([]);
    if (url === "/api/knowledge/search?q=%E5%AE%89%E5%85%A8%E5%81%9C%E6%9C%BA&limit=5") return response([{
      citation_id: "K1", document_id: "document-1", document_title: "安全规程",
      version_id: "version-2", version_number: 2, original_filename: "sop.md",
      chunk_ordinal: 0, content: "安全停机前先切断电源。", char_start: 0, char_end: 12,
      content_sha256: "c".repeat(64), score: 128,
    }]);
    throw new Error(`Unexpected request: ${url}`);
  }));
  const wrapper = mount(KnowledgeView, { props: { canManage: false } });
  await flushPromises();

  await wrapper.get(".knowledge-search input").setValue("安全停机");
  await wrapper.get(".knowledge-search form").trigger("submit");
  await flushPromises();

  expect(wrapper.text()).toContain("K1 / SCORE 128");
  expect(wrapper.text()).toContain("安全规程 · V2 · 片段 1");
  expect(wrapper.text()).toContain("安全停机前先切断电源。");
  expect(wrapper.text()).toContain("cccccccccccc");
  wrapper.unmount();
});

test("empty knowledge search explicitly refuses speculative evidence", async () => {
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    if (url === "/api/knowledge/tutorials") return response([]);
    if (url === "/api/knowledge/documents?limit=100") return response([]);
    if (url.includes("/api/knowledge/search?")) return response([]);
    throw new Error(`Unexpected request: ${url}`);
  }));
  const wrapper = mount(KnowledgeView, { props: { canManage: false } });
  await flushPromises();

  await wrapper.get(".knowledge-search input").setValue("不存在知识");
  await wrapper.get(".knowledge-search form").trigger("submit");
  await flushPromises();

  expect(wrapper.text()).toContain("不会生成推测答案");
  wrapper.unmount();
});

test("admin creates an equipment document with scoped metadata", async () => {
  authPrincipal.value = {
    user_id: "admin-1", email: "admin@example.test", tenant_id: "tenant-1",
    tenant_name: "测试租户", role: "admin", csrf_token: "csrf-token", auth_method: "local",
  };
  let requestBody: Record<string, unknown> | null = null;
  const detail = {
    id: "equipment-doc-1", title: "FM-1000 安全规程", created_by: "admin-1",
    created_at: "2026-12-03T00:00:00Z", updated_at: "2026-12-03T00:00:00Z",
    document_kind: "equipment", equipment_asset_id: "asset-1", asset_code: "CNC-A-01",
    line_id: "line-1", line_code: "A", manufacturer: "Forge Machines",
    equipment_model: "FM-1000", equipment_type: "CNC", document_category: "safety",
    language_code: "zh-CN", business_version: "2026.1", effective_from: "2026-12-03",
    effective_to: null, publication_status: "draft", validity_status: "draft",
    approved_by: null, approved_at: null, versions: [],
  };
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (url === "/api/knowledge/tutorials") return response([]);
    if (url === "/api/knowledge/documents?limit=100") return response([]);
    if (url === "/api/knowledge/equipment-assets") return response([{
      id: "asset-1", line_id: "line-1", line_code: "A", line_name: "A 线",
      asset_code: "CNC-A-01", name: "一号机床", manufacturer: "Forge Machines",
      model: "FM-1000", equipment_type: "CNC", active: true, created_by: "admin-1",
      created_at: "2026-12-03T00:00:00Z", updated_at: "2026-12-03T00:00:00Z",
    }]);
    if (url === "/api/manufacturing/access/catalog") return response({ lines: [{
      id: "line-1", code: "A", name: "A 线", factory_id: "factory-1", factory_code: "F1",
    }] });
    if (url === "/api/knowledge/documents" && init?.method === "POST") {
      requestBody = JSON.parse(String(init.body)) as Record<string, unknown>;
      return response(detail, 201);
    }
    if (url === "/api/knowledge/documents/equipment-doc-1") return response(detail);
    throw new Error(`Unexpected request: ${url}`);
  }));
  const wrapper = mount(KnowledgeView, { props: { canManage: true, canAdmin: true } });
  await flushPromises();

  await wrapper.get(".knowledge-create select").setValue("equipment");
  await wrapper.get(".knowledge-create input[placeholder*='A 产线']").setValue("FM-1000 安全规程");
  const category = wrapper.findAll(".knowledge-create select")[2];
  await category.setValue("safety");
  await wrapper.get(".knowledge-create button").trigger("click");
  await flushPromises();

  expect(requestBody).toMatchObject({
    title: "FM-1000 安全规程", document_kind: "equipment",
    equipment: { asset_id: "asset-1", category: "safety", language_code: "zh-CN" },
  });
  expect(wrapper.text()).toContain("草稿未批准");
});

test("viewer never sees equipment administration controls", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => response([])));
  const wrapper = mount(KnowledgeView, { props: { canManage: false, canAdmin: false } });
  await flushPromises();
  expect(wrapper.find(".asset-create").exists()).toBe(false);
  expect(wrapper.find(".knowledge-create").exists()).toBe(false);
});

test("admin publishes an evidence-bound tutorial with a high-risk gate", async () => {
  authPrincipal.value = {
    user_id: "admin-1", email: "admin@example.test", tenant_id: "tenant-1",
    tenant_name: "测试租户", role: "admin", csrf_token: "csrf-token", auth_method: "local",
  };
  const detail = {
    id: "doc-1", title: "FM-1000 停机规程", created_by: "admin-1",
    created_at: "2026-12-03T00:00:00Z", updated_at: "2026-12-03T00:00:00Z",
    document_kind: "equipment", equipment_asset_id: "asset-1", asset_code: "CNC-A-01",
    line_id: "line-1", line_code: "A", manufacturer: "Forge Machines",
    equipment_model: "FM-1000", equipment_type: "CNC", document_category: "safety",
    language_code: "zh-CN", business_version: "2026.1", effective_from: "2026-12-03",
    effective_to: null, publication_status: "approved", validity_status: "effective",
    approved_by: "admin-1", approved_at: "2026-12-03T01:00:00Z", versions: [{
      id: "version-1", version_number: 1, original_filename: "sop.md", extension: "md",
      media_type: "text/markdown", byte_size: 20, sha256: "a".repeat(64), status: "completed",
      parser: "utf8_text_v1", attempt_count: 1, error_code: null, created_by: "admin-1",
      created_at: "2026-12-03T00:00:00Z", started_at: null, finished_at: null,
    }],
  };
  const chunks = [
    { ordinal: 0, content: "通知现场负责人并停止进料。", char_start: 0, char_end: 14, content_sha256: "b".repeat(64), locator: {} },
    { ordinal: 1, content: "切断主电源并执行上锁挂牌。", char_start: 15, char_end: 30, content_sha256: "c".repeat(64), locator: {} },
  ];
  let tutorialBody: Record<string, unknown> | null = null;
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (url === "/api/knowledge/documents?limit=100") return response([{ ...detail, versions: undefined, latest_version_id: "version-1", version_number: 1, original_filename: "sop.md", status: "completed", error_code: null, version_created_at: null }]);
    if (url === "/api/knowledge/tutorials" && init?.method === "POST") {
      tutorialBody = JSON.parse(String(init.body)) as Record<string, unknown>;
      expect(init.headers).toMatchObject({ "X-CSRF-Token": "csrf-token" });
      return response({ id: "tutorial-1" }, 201);
    }
    if (url === "/api/knowledge/tutorials") return response([]);
    if (url === "/api/knowledge/equipment-assets") return response([]);
    if (url === "/api/manufacturing/access/catalog") return response({ lines: [] });
    if (url === "/api/knowledge/documents/doc-1") return response(detail);
    if (url.endsWith("/versions/version-1/chunks")) return response(chunks);
    throw new Error(`Unexpected request: ${url}`);
  }));
  const wrapper = mount(KnowledgeView, { props: { canManage: true, canAdmin: true } });
  await flushPromises();

  await wrapper.get(".tutorial-builder > button").trigger("click");
  const editors = wrapper.findAll(".tutorial-step-editor");
  await editors[1].get("select").setValue("high");
  const safetyInputs = editors[1].findAll(".safety-fields input");
  await safetyInputs[0].setValue("护目镜,绝缘手套");
  await safetyInputs[1].setValue(true);
  await safetyInputs[2].setValue(true);
  await safetyInputs[3].setValue("我已确认停机、断电并完成上锁挂牌");
  await wrapper.get(".tutorial-builder > button:last-child").trigger("click");
  await flushPromises();

  expect(tutorialBody).toMatchObject({
    document_id: "doc-1", document_version_id: "version-1",
    steps: [
      { chunk_ordinal: 0, risk_level: "low" },
      {
        chunk_ordinal: 1, risk_level: "high", required_ppe: ["护目镜", "绝缘手套"],
        requires_shutdown: true, requires_loto: true,
        confirmation_prompt: "我已确认停机、断电并完成上锁挂牌",
      },
    ],
  });
});

test("viewer confirms a high-risk tutorial step with the issued one-time token", async () => {
  authPrincipal.value = {
    user_id: "viewer-1", email: "viewer@example.test", tenant_id: "tenant-1",
    tenant_name: "测试租户", role: "viewer", csrf_token: "viewer-csrf", auth_method: "local",
  };
  const tutorial = {
    id: "tutorial-1", title: "安全停机", trigger_question: "如何安全停机", status: "published",
    document_id: "doc-1", document_version_id: "version-1", asset_code: "CNC-A-01",
    asset_name: "一号机床", manufacturer: "Forge Machines", equipment_model: "FM-1000",
    equipment_type: "CNC", line_code: "A", document_title: "停机规程", business_version: "1.0",
    effective_from: "2026-12-03", effective_to: null, version_number: 1, original_filename: "sop.md",
    step_count: 1, has_high_risk: true, created_at: "2026-12-03T00:00:00Z", published_at: "2026-12-03T00:00:00Z",
  };
  const commands: Array<Record<string, string>> = [];
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (url === "/api/knowledge/documents?limit=100") return response([]);
    if (url === "/api/knowledge/tutorials" && !init?.method) return response([tutorial]);
    if (url === "/api/knowledge/tutorials/command" && init?.method === "POST") {
      const body = JSON.parse(String(init.body)) as Record<string, string>;
      commands.push(body);
      const confirmed = body.command.startsWith("确认安全条件");
      return response({
        interaction_id: body.interaction_id, tutorial_id: "tutorial-1", status: "active",
        action: confirmed ? "confirm" : "start", blocked: !confirmed,
        confirmation_token: confirmed ? null : "A1B2C3D4", step: null,
        answer: confirmed ? "安全条件已由用户确认。" : "高风险步骤等待现场确认。",
      });
    }
    throw new Error(`Unexpected request: ${url}`);
  }));
  const wrapper = mount(KnowledgeView, { props: { canManage: false, canAdmin: false } });
  await flushPromises();

  await wrapper.get(".tutorial-cards button").trigger("click");
  await flushPromises();
  expect(wrapper.get(".tutorial-actions button:last-child").attributes("disabled")).toBeDefined();
  await wrapper.get(".safety-confirm").trigger("click");
  await flushPromises();

  expect(commands).toHaveLength(2);
  expect(commands[0].command).toBe("设备教程 CNC-A-01 如何安全停机");
  expect(commands[1]).toMatchObject({
    interaction_id: commands[0].interaction_id,
    command: "确认安全条件 A1B2C3D4",
  });
});
