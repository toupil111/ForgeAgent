import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, expect, test, vi } from "vitest";
import App from "./App.vue";
import { clearAuth } from "./api/auth";

const principal = { user_id: "user-1", email: "admin@example.test", tenant_id: "tenant-1",
  tenant_name: "演示工厂", role: "admin", csrf_token: "csrf-1", auth_method: "local" };

const session = { id: "session-1", title: "生产分析会话", created_at: "2026-12-01T00:00:00Z", updated_at: "2026-12-01T00:00:00Z" };
const response = (body: unknown, status = 200) => ({
  ok: status >= 200 && status < 300, status, json: async () => body,
}) as Response;
const turn = (id: string, index: number, status: string, result: string | null = null) => ({
  id, prompt: "生产分析 2026-12-01 A", status, result, turn_index: index,
  approval_status: status === "waiting_approval" ? "pending" : null,
  created_at: "2026-12-01T00:00:00Z", updated_at: "2026-12-01T00:00:01Z",
});
const detail = (id: string, status: string, found: boolean) => ({
  ...turn(id, id === "run-1" ? 1 : 2, status, status === "completed" ? "分析完成" : null),
  session_id: "session-1", approval: null,
  steps: [{ sequence: 1, kind: "tool", status: "completed", payload: {
    name: "manufacturing_daily_analysis", result: { found },
  }, created_at: "2026-12-01T00:00:00Z" }],
});

class FakeEventSource {
  static streams: FakeEventSource[] = [];
  readonly listeners = new Map<string, (event: MessageEvent) => void>();
  readonly close = vi.fn();
  onopen: ((event: Event) => void) | null = null;
  onerror: ((event: Event) => void) | null = null;
  constructor(readonly url: string) { FakeEventSource.streams.push(this); }
  addEventListener(kind: string, listener: (event: MessageEvent) => void): void { this.listeners.set(kind, listener); }
  emit(kind: string, id: number): void {
    this.listeners.get(kind)?.(new MessageEvent(kind, {
      data: JSON.stringify({ id, kind, payload: {}, created_at: "2026-12-01T00:00:00Z" }),
    }));
  }
}

afterEach(() => {
  clearAuth();
  vi.unstubAllGlobals();
  localStorage.clear();
  window.location.hash = "";
  FakeEventSource.streams.length = 0;
});

test("opens a global report view from a direct hash and returns to the session workspace", async () => {
  window.location.hash = "#/reports";
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url === "/api/auth/me") return response(principal);
    if (url === "/api/health") return response({ status: "ok" });
    if (url === "/api/sessions") return response({ items: [], next_cursor: null });
    if (url === "/api/operations/reports?limit=20") return response({ items: [], next_cursor: null });
    throw new Error(`Unexpected request: ${url}`);
  }));
  const wrapper = mount(App);
  await flushPromises();

  expect(wrapper.get("a[href='#/reports']").attributes("aria-current")).toBe("page");
  expect(wrapper.text()).toContain("暂无已完成且可下载的生产分析报告");
  window.location.hash = "#/workspace";
  window.dispatchEvent(new Event("hashchange"));
  await flushPromises();
  expect(wrapper.get("a[href='#/workspace']").attributes("aria-current")).toBe("page");
  expect(wrapper.get(".workspace").isVisible()).toBe(true);
  wrapper.unmount();
});

test("shows API health and the limited demo follow-up boundary", async () => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url === "/api/auth/me") return response(principal);
    if (url === "/api/health") return response({ status: "ok" });
    if (url === "/api/sessions") return response({ items: [], next_cursor: null });
    throw new Error(`Unexpected request: ${url}`);
  }));
  const wrapper = mount(App);
  await flushPromises();

  expect(wrapper.text()).toContain("API 已连接");
  expect(wrapper.text()).toContain("会话历史用于展示与追踪");
  expect(wrapper.text()).toContain("仅对精确追问“那昨天呢？”读取最近已完成的同会话固定命令");
  expect(wrapper.text()).toContain("不具备自然语言记忆");
  wrapper.unmount();
});

test("discloses external processing before submission and shows the saved Run binding", async () => {
  let created = false;
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    if (url === "/api/auth/me") return response(principal);
    if (url === "/api/health") return response({ status: "ok" });
    if (url === "/api/runs/model-options") return response({ options: [
      { id: "demo", label: "规则演示模型", external: false, disclosure: null },
      { id: "deepseek-flash", label: "DeepSeek Flash", external: true, disclosure: "仅用于本地演示数据。" },
    ] });
    if (url === "/api/sessions") return response({ items: [session], next_cursor: null });
    if (url === "/api/sessions/session-1/runs" && init?.method === "POST") {
      created = true;
      return response({ id: "run-flash", session_id: "session-1", turn_index: 1, status: "queued" }, 202);
    }
    if (url === "/api/sessions/session-1/runs") return response({
      items: created ? [{ ...turn("run-flash", 1, "completed", "分析完成"),
        model_provider: "deepseek", model_name: "deepseek-flash", prompt_version: "m5.4-v1" }] : [],
      next_before_turn: null,
    });
    if (url === "/api/runs/run-flash") return response({
      ...detail("run-flash", "completed", true),
      model_provider: "deepseek", model_name: "deepseek-flash", prompt_version: "m5.4-v1",
    });
    if (url === "/api/runs/run-flash/events/history?after_id=0") return response({ items: [], next_after_id: null });
    if (url === "/api/runs/run-flash/audit?limit=20") return response({ items: [], next_before_id: null });
    throw new Error(`Unexpected request: ${url}`);
  });
  vi.stubGlobal("fetch", fetchMock);
  const wrapper = mount(App);
  await flushPromises();

  expect((wrapper.get("#run-model").element as HTMLSelectElement).value).toBe("demo");
  expect(wrapper.get(".model-disclosure").text()).toContain("在本地运行规则演示模型");
  await wrapper.get("#run-model").setValue("deepseek-flash");
  expect(wrapper.get(".model-disclosure").text()).toContain("本轮输入、所选会话历史和工具结果会发送给 DeepSeek");
  await wrapper.get("#prompt-input").setValue("生产分析 2026-12-01 A");
  await wrapper.get(".composer").trigger("submit");
  await flushPromises();

  const createCall = fetchMock.mock.calls.find(([url, init]) =>
    url === "/api/sessions/session-1/runs" && init?.method === "POST",
  );
  expect(createCall).toBeDefined();
  expect(JSON.parse(createCall?.[1]?.body as string)).toMatchObject({
    prompt: "生产分析 2026-12-01 A", model: "deepseek-flash",
  });
  expect(wrapper.get(".run-model-meta").text()).toContain("deepseek · deepseek-flash · Prompt m5.4-v1");
  expect(wrapper.get(".message-meta").text()).toBe("deepseek-flash");
  expect((wrapper.get("#run-model").element as HTMLSelectElement).value).toBe("demo");
  wrapper.unmount();
});

test("shows a historical external binding even when that model is no longer available", async () => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url === "/api/auth/me") return response(principal);
    if (url === "/api/health") return response({ status: "ok" });
    if (url === "/api/runs/model-options") return response({ options: [
      { id: "demo", label: "规则演示模型", external: false, disclosure: null },
    ] });
    if (url === "/api/sessions") return response({ items: [session], next_cursor: null });
    if (url === "/api/sessions/session-1/runs") return response({ items: [
      { ...turn("run-1", 1, "completed", "分析完成"),
        model_provider: "deepseek", model_name: "deepseek-v4-pro", prompt_version: "m5.4-v1" },
    ], next_before_turn: null });
    if (url === "/api/runs/run-1") return response({ ...detail("run-1", "completed", true),
      model_provider: "deepseek", model_name: "deepseek-v4-pro", prompt_version: "m5.4-v1" });
    if (url === "/api/runs/run-1/events/history?after_id=0") return response({ items: [], next_after_id: null });
    if (url === "/api/runs/run-1/audit?limit=20") return response({ items: [], next_before_id: null });
    throw new Error(`Unexpected request: ${url}`);
  }));
  const wrapper = mount(App);
  await flushPromises();

  expect((wrapper.get("#run-model").element as HTMLSelectElement).value).toBe("demo");
  expect(wrapper.get(".run-model-meta").text()).toContain("deepseek-v4-pro");
  expect(wrapper.get(".message-meta").text()).toBe("deepseek-v4-pro");
  wrapper.unmount();
});

test("refreshes stale model options after a model becomes unavailable", async () => {
  let externalAvailable = true;
  let optionReads = 0;
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    if (url === "/api/auth/me") return response(principal);
    if (url === "/api/health") return response({ status: "ok" });
    if (url === "/api/runs/model-options") {
      optionReads += 1;
      return response({ options: [
        { id: "demo", label: "规则演示模型", external: false, disclosure: null },
        ...(externalAvailable ? [{ id: "deepseek-flash", label: "DeepSeek Flash", external: true,
          disclosure: "仅用于本地演示数据。" }] : []),
      ] });
    }
    if (url === "/api/sessions") return response({ items: [session], next_cursor: null });
    if (url === "/api/sessions/session-1/runs" && init?.method === "POST") {
      externalAvailable = false;
      return response({ detail: "Selected model is unavailable" }, 422);
    }
    if (url === "/api/sessions/session-1/runs") return response({ items: [], next_before_turn: null });
    throw new Error(`Unexpected request: ${url}`);
  });
  vi.stubGlobal("fetch", fetchMock);
  const wrapper = mount(App);
  await flushPromises();

  expect(wrapper.get(".model-refresh").text()).toBe("刷新模型选项");
  await wrapper.get("#run-model").setValue("deepseek-flash");
  await wrapper.get("#prompt-input").setValue("生产分析 2026-12-01 A");
  await wrapper.get(".composer").trigger("submit");
  await flushPromises();
  expect(wrapper.get(".error-notice").text()).toContain("模型可用");
  expect((wrapper.get("#run-model").element as HTMLSelectElement).value).toBe("deepseek-flash");

  await wrapper.get(".model-refresh").trigger("click");
  await flushPromises();
  expect(optionReads).toBe(2);
  expect(wrapper.get("#run-model").findAll("option")).toHaveLength(1);
  expect((wrapper.get("#run-model").element as HTMLSelectElement).value).toBe("demo");
  expect(wrapper.get(".model-disclosure").text()).toContain("在本地运行规则演示模型");
  expect((wrapper.get("#prompt-input").element as HTMLTextAreaElement).value).toBe("生产分析 2026-12-01 A");
  wrapper.unmount();
});

test("opens an older completed Run and offers only its saved Excel report", async () => {
  const digest = "a".repeat(64);
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url === "/api/auth/me") return response(principal);
    if (url === "/api/health") return response({ status: "ok" });
    if (url === "/api/sessions") return response({ items: [session], next_cursor: null });
    if (url === "/api/sessions/session-1/runs") {
      return response({ items: [turn("run-2", 2, "completed", "没有匹配记录"), turn("run-1", 1, "completed", "分析完成")], next_before_turn: null });
    }
    if (url === "/api/runs/run-1") return response(detail("run-1", "completed", true));
    if (url === "/api/runs/run-2") return response(detail("run-2", "completed", false));
    if (url === "/api/runs/run-1/audit?limit=20") return response({
      items: [{ id: 8, run_id: "run-1", action: "report_generated", actor: null,
        details: { size_bytes: 12345, sha256: digest }, created_at: "2026-12-01T00:00:02Z" }],
      next_before_id: null,
    });
    if (url === "/api/runs/run-2/audit?limit=20") return response({ items: [], next_before_id: null });
    if (url.endsWith("/events/history?after_id=0")) return response({ items: [], next_after_id: null });
    throw new Error(`Unexpected request: ${url}`);
  }));
  const wrapper = mount(App);
  await flushPromises();

  expect(wrapper.text()).toContain("TURN 01");
  expect(wrapper.text()).toContain("TURN 02");
  expect(wrapper.find(".report-download").exists()).toBe(false);
  expect(wrapper.text()).toContain("没有匹配的生产、质量或设备记录");
  expect(wrapper.text()).toContain("这次 Run 暂无审计记录");

  await wrapper.get(".turn-card:first-child .turn-selector").trigger("click");
  await flushPromises();
  expect(wrapper.get(".report-download").text()).toContain("下载 Excel 报告");
  expect(wrapper.text()).toContain("模拟数据 · 未审批");
  expect(wrapper.text()).toContain("生成 12,345 字节");
  expect(wrapper.text()).toContain(digest);

  await wrapper.get(".turn-card:last-child .turn-selector").trigger("click");
  await flushPromises();
  expect(wrapper.text()).toContain("这次 Run 暂无审计记录");
  expect(wrapper.text()).not.toContain(digest);
  wrapper.unmount();
});

test("recovers a waiting approval Run, submits a decision and unlocks the report", async () => {
  let runStatus = "waiting_approval";
  let approvalStatus = "pending";
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    if (url === "/api/auth/me") return response(principal);
    if (url === "/api/health") return response({ status: "ok" });
    if (url === "/api/sessions") return response({ items: [session], next_cursor: null });
    if (url === "/api/sessions/session-1/runs") {
      return response({ items: [{ ...turn("run-1", 1, runStatus), approval_status: approvalStatus }], next_before_turn: null });
    }
    if (url === "/api/runs/run-1") return response({
      ...detail("run-1", runStatus, true),
      result: runStatus === "completed" ? "分析完成" : null,
      approval: { status: approvalStatus, actor: null, comment: null, decided_at: null },
      steps: [...detail("run-1", runStatus, true).steps, { sequence: 2, kind: "model", status: "completed", payload: { answer: "生产分析（模拟数据）：实际 170。" }, created_at: "2026-12-01T00:00:01Z" }],
    });
    if (url === "/api/runs/run-1/audit?limit=20") return response({
      items: approvalStatus === "approved"
        ? [{ id: 9, run_id: "run-1", action: "approval_decided", actor: "local_demo_reviewer",
          details: { decision: "approved" }, created_at: "2026-12-01T00:00:02Z" }]
        : [],
      next_before_id: null,
    });
    if (url === "/api/runs/run-1/events/history?after_id=0") {
      return response({ items: [{ id: 2, kind: "approval_requested", payload: {}, created_at: "2026-12-01T00:00:00Z" }], next_after_id: null });
    }
    if (url === "/api/runs/run-1/approval" && init?.method === "POST") {
      runStatus = "queued";
      approvalStatus = "approved";
      return response({ accepted: true, status: "queued", decision: "approved" }, 202);
    }
    throw new Error(`Unexpected request: ${url}`);
  });
  vi.stubGlobal("fetch", fetchMock);
  vi.stubGlobal("EventSource", FakeEventSource);
  const wrapper = mount(App);
  await flushPromises();

  expect(wrapper.text()).toContain("报告等待审批");
  expect(wrapper.text()).toContain("本地账号不等同企业签发身份");
  expect(wrapper.find(".report-download").exists()).toBe(false);
  await wrapper.get(".approval-accept").trigger("click");
  await flushPromises();
  expect(fetchMock).toHaveBeenCalledWith(
    "/api/runs/run-1/approval", expect.objectContaining({ body: JSON.stringify({ decision: "approved" }) }),
  );
  expect(wrapper.find(".report-download").exists()).toBe(false);
  await wrapper.get(".audit-heading button").trigger("click");
  await flushPromises();
  expect(wrapper.text()).toContain("批准交付 · 操作人 local_demo_reviewer");

  runStatus = "completed";
  FakeEventSource.streams[0].emit("run_completed", 3);
  await flushPromises();
  expect(wrapper.get(".report-download").text()).toContain("下载 Excel 报告");
  expect(wrapper.text()).toContain("本地演示审批已通过");
  wrapper.unmount();
});

test("reloads history after a temporary event-history error", async () => {
  let historyReads = 0;
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url === "/api/auth/me") return response(principal);
    if (url === "/api/health") return response({ status: "ok" });
    if (url === "/api/sessions") return response({ items: [session], next_cursor: null });
    if (url === "/api/sessions/session-1/runs") return response({ items: [turn("run-1", 1, "completed", "分析完成")], next_before_turn: null });
    if (url === "/api/runs/run-1") return response(detail("run-1", "completed", true));
    if (url === "/api/runs/run-1/audit?limit=20") return response({ items: [], next_before_id: null });
    if (url === "/api/runs/run-1/events/history?after_id=0") {
      historyReads += 1;
      if (historyReads === 1) throw new Error("temporary DB error");
      return response({ items: [{ id: 5, kind: "run_completed", payload: {}, created_at: "2026-12-01T00:00:02Z" }], next_after_id: null });
    }
    throw new Error(`Unexpected request: ${url}`);
  }));
  const wrapper = mount(App);
  await flushPromises();
  expect(wrapper.text()).toContain("历史事件读取失败");
  await wrapper.get(".error-notice button").trigger("click");
  await flushPromises();
  expect(wrapper.findAll(".timeline-item")).toHaveLength(1);
  expect(wrapper.text()).not.toContain("历史事件读取失败");
  wrapper.unmount();
});

test("requires login before loading any tenant workspace data", async () => {
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    if (url === "/api/auth/me") return response({}, 401);
    if (url === "/api/auth/login" && init?.method === "POST") return response(principal);
    if (url === "/api/health") return response({ status: "ok" });
    if (url === "/api/sessions") return response({ items: [], next_cursor: null });
    throw new Error(`Unexpected request: ${url}`);
  });
  vi.stubGlobal("fetch", fetchMock);
  const wrapper = mount(App);
  await flushPromises();

  expect(wrapper.get("#login-heading").text()).toContain("登录工作台");
  expect(fetchMock.mock.calls.some(([url]) => url === "/api/sessions")).toBe(false);
  await wrapper.get("#auth-email").setValue("admin@example.test");
  await wrapper.get("#auth-password").setValue("local-password");
  await wrapper.get(".auth-form").trigger("submit");
  await flushPromises();
  expect(fetchMock).toHaveBeenCalledWith("/api/auth/login", expect.objectContaining({
    method: "POST", credentials: "same-origin",
    body: JSON.stringify({ email: "admin@example.test", password: "local-password" }),
  }));
  expect(wrapper.text()).toContain("演示工厂");
  expect(wrapper.text()).toContain("管理员 · admin@example.test");
  expect(wrapper.find("#auth-password").exists()).toBe(false);
  wrapper.unmount();
});

test("logout clears the selected session and unmounts tenant content", async () => {
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    if (url === "/api/auth/me") return response(principal);
    if (url === "/api/auth/logout" && init?.method === "POST") return response({ status: "ok" });
    if (url === "/api/health") return response({ status: "ok" });
    if (url === "/api/sessions") return response({ items: [session], next_cursor: null });
    if (url === "/api/sessions/session-1/runs") return response({ items: [], next_before_turn: null });
    throw new Error(`Unexpected request: ${url}`);
  });
  vi.stubGlobal("fetch", fetchMock);
  const wrapper = mount(App);
  await flushPromises();
  expect(wrapper.text()).toContain("生产分析会话");
  expect(localStorage.getItem("forgeagent.selectedSessionId")).toBe("session-1");

  await wrapper.get(".logout-action").trigger("click");
  await flushPromises();
  expect(fetchMock).toHaveBeenCalledWith("/api/auth/logout", expect.objectContaining({
    method: "POST", headers: { "X-CSRF-Token": "csrf-1" },
  }));
  expect(wrapper.get("#login-heading").text()).toContain("登录工作台");
  expect(wrapper.text()).not.toContain("生产分析会话");
  expect(localStorage.getItem("forgeagent.selectedSessionId")).toBeNull();
  wrapper.unmount();
});

test("a 401 from a tenant query hides the mounted workspace", async () => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url === "/api/auth/me") return response(principal);
    if (url === "/api/health") return response({ status: "ok" });
    if (url === "/api/sessions") return response({}, 401);
    throw new Error(`Unexpected request: ${url}`);
  }));
  const wrapper = mount(App);
  await flushPromises();
  expect(wrapper.get("#login-heading").text()).toContain("登录工作台");
  expect(wrapper.find(".workspace").exists()).toBe(false);
  wrapper.unmount();
});

test("a 401 after loading a Run removes its session and audit evidence", async () => {
  const digest = "b".repeat(64);
  let auditReads = 0;
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url === "/api/auth/me") return response(principal);
    if (url === "/api/health") return response({ status: "ok" });
    if (url === "/api/sessions") return response({ items: [session], next_cursor: null });
    if (url === "/api/sessions/session-1/runs") {
      return response({ items: [turn("run-1", 1, "completed", "分析完成")], next_before_turn: null });
    }
    if (url === "/api/runs/run-1") return response(detail("run-1", "completed", true));
    if (url === "/api/runs/run-1/events/history?after_id=0") return response({ items: [], next_after_id: null });
    if (url === "/api/runs/run-1/audit?limit=20") {
      auditReads += 1;
      return auditReads === 1
        ? response({ items: [{ id: 8, run_id: "run-1", action: "report_generated", actor: "user-1",
          details: { size_bytes: 12345, sha256: digest }, created_at: "2026-12-01T00:00:02Z" }], next_before_id: null })
        : response({}, 401);
    }
    throw new Error(`Unexpected request: ${url}`);
  }));
  const wrapper = mount(App);
  await flushPromises();
  expect(wrapper.text()).toContain("生产分析会话");
  expect(wrapper.text()).toContain(digest);

  await wrapper.get(".audit-heading button").trigger("click");
  await flushPromises();
  expect(wrapper.get("#login-heading").text()).toContain("登录工作台");
  expect(wrapper.text()).not.toContain("生产分析会话");
  expect(wrapper.text()).not.toContain(digest);
  expect(localStorage.getItem("forgeagent.selectedSessionId")).toBeNull();
  wrapper.unmount();
});

test("a 401 from the selected Run report download clears the workspace", async () => {
  const fetchMock = vi.fn(async (url: string) => {
    if (url === "/api/auth/me") return response(principal);
    if (url === "/api/health") return response({ status: "ok" });
    if (url === "/api/sessions") return response({ items: [session], next_cursor: null });
    if (url === "/api/sessions/session-1/runs") {
      return response({ items: [turn("run-1", 1, "completed", "分析完成")], next_before_turn: null });
    }
    if (url === "/api/runs/run-1") return response(detail("run-1", "completed", true));
    if (url === "/api/runs/run-1/events/history?after_id=0") return response({ items: [], next_after_id: null });
    if (url === "/api/runs/run-1/audit?limit=20") return response({ items: [], next_before_id: null });
    if (url === "/api/runs/run-1/report.xlsx") return response({}, 401);
    throw new Error(`Unexpected request: ${url}`);
  });
  vi.stubGlobal("fetch", fetchMock);
  const wrapper = mount(App);
  await flushPromises();
  expect(wrapper.text()).toContain("生产分析会话");

  await wrapper.get(".report-download").trigger("click");
  await flushPromises();
  expect(fetchMock).toHaveBeenCalledWith("/api/runs/run-1/report.xlsx", expect.objectContaining({ credentials: "same-origin" }));
  expect(wrapper.get("#login-heading").text()).toContain("登录工作台");
  expect(wrapper.text()).not.toContain("生产分析会话");
  wrapper.unmount();
});

test("a 401 from the global report list download clears the workspace", async () => {
  window.location.hash = "#/reports";
  const report = { run_id: "run-1", session_id: "session-1", turn_index: 1,
    prompt: "生产分析 2026-12-01 A", status: "completed", approval_status: "approved",
    actor: "user-1", created_at: "2026-12-01T00:00:00Z", updated_at: "2026-12-01T00:00:01Z",
    decided_at: "2026-12-01T00:00:01Z", production_date: "2026-12-01", line_id: "A",
    download_url: "/api/runs/run-1/report.xlsx" };
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url === "/api/auth/me") return response(principal);
    if (url === "/api/health") return response({ status: "ok" });
    if (url === "/api/sessions") return response({ items: [], next_cursor: null });
    if (url === "/api/operations/reports?limit=20") return response({ items: [report], next_cursor: null });
    if (url === "/api/runs/run-1/report.xlsx") return response({}, 401);
    throw new Error(`Unexpected request: ${url}`);
  }));
  const wrapper = mount(App);
  await flushPromises();
  expect(wrapper.get(".report-row").text()).toContain("生产分析 2026-12-01 A");

  await wrapper.get(".report-row .record-action").trigger("click");
  await flushPromises();
  expect(wrapper.get("#login-heading").text()).toContain("登录工作台");
  expect(wrapper.find(".report-row").exists()).toBe(false);
  wrapper.unmount();
});

test("signing into another account starts with that account's own workspace", async () => {
  const otherPrincipal = { ...principal, user_id: "user-2", tenant_id: "tenant-2",
    tenant_name: "另一家工厂", email: "other@example.test", role: "viewer", csrf_token: "csrf-2" };
  const otherSession = { ...session, id: "session-2", title: "租户二会话" };
  let account: "first" | "second" | "signed-out" = "first";
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (url === "/api/auth/me") return response(principal);
    if (url === "/api/auth/logout" && init?.method === "POST") {
      account = "signed-out";
      return response({ status: "ok" });
    }
    if (url === "/api/auth/login" && init?.method === "POST") {
      account = "second";
      return response(otherPrincipal);
    }
    if (url === "/api/health") return response({ status: "ok" });
    if (url === "/api/sessions") return response({ items: [account === "first" ? session : otherSession], next_cursor: null });
    if (url === "/api/sessions/session-1/runs") {
      return response({ items: [turn("run-1", 1, "completed", "第一家工厂的分析")], next_before_turn: null });
    }
    if (url === "/api/sessions/session-2/runs") return response({ items: [], next_before_turn: null });
    if (url === "/api/runs/run-1") return response({ ...detail("run-1", "completed", true), result: "第一家工厂的分析" });
    if (url === "/api/runs/run-1/audit?limit=20") return response({ items: [], next_before_id: null });
    if (url === "/api/runs/run-1/events/history?after_id=0") return response({ items: [], next_after_id: null });
    throw new Error(`Unexpected request: ${url}`);
  }));
  const wrapper = mount(App);
  await flushPromises();
  expect(wrapper.text()).toContain("生产分析会话");
  expect(wrapper.text()).toContain("第一家工厂的分析");
  expect(localStorage.getItem("forgeagent.selectedSessionId")).toBe("session-1");

  await wrapper.get(".logout-action").trigger("click");
  await flushPromises();
  await wrapper.get("#auth-email").setValue(otherPrincipal.email);
  await wrapper.get("#auth-password").setValue("local-password");
  await wrapper.get(".auth-form").trigger("submit");
  await flushPromises();
  expect(wrapper.text()).toContain("另一家工厂");
  expect(wrapper.text()).toContain("租户二会话");
  expect(wrapper.text()).not.toContain("生产分析会话");
  expect(wrapper.text()).not.toContain("第一家工厂的分析");
  expect(localStorage.getItem("forgeagent.selectedSessionId")).toBe("session-2");
  wrapper.unmount();
});

test("returning to a tab after another tenant signs in removes the old workspace", async () => {
  const otherPrincipal = { ...principal, user_id: "user-2", tenant_id: "tenant-2",
    tenant_name: "另一家工厂", email: "other@example.test", role: "viewer", csrf_token: "csrf-2" };
  const otherSession = { ...session, id: "session-2", title: "租户二会话" };
  let currentAccount: "first" | "second" = "first";
  const fetchMock = vi.fn(async (url: string) => {
    if (url === "/api/auth/me") return response(currentAccount === "first" ? principal : otherPrincipal);
    if (url === "/api/health") return response({ status: "ok" });
    if (url === "/api/sessions") return response({
      items: [currentAccount === "first" ? session : otherSession], next_cursor: null,
    });
    if (url === "/api/sessions/session-1/runs") {
      return response({ items: [turn("run-1", 1, "completed", "第一家工厂的分析")], next_before_turn: null });
    }
    if (url === "/api/sessions/session-2/runs") return response({ items: [], next_before_turn: null });
    if (url === "/api/runs/run-1") return response({ ...detail("run-1", "completed", true), result: "第一家工厂的分析" });
    if (url === "/api/runs/run-1/audit?limit=20") return response({ items: [], next_before_id: null });
    if (url === "/api/runs/run-1/events/history?after_id=0") return response({ items: [], next_after_id: null });
    throw new Error(`Unexpected request: ${url}`);
  });
  vi.stubGlobal("fetch", fetchMock);
  const wrapper = mount(App);
  await flushPromises();
  expect(wrapper.text()).toContain("第一家工厂的分析");
  expect(localStorage.getItem("forgeagent.selectedSessionId")).toBe("session-1");

  // 另一标签的登录覆盖了同源 Cookie；当前标签只在重新获得焦点时发现变化。
  currentAccount = "second";
  window.dispatchEvent(new Event("focus"));
  await flushPromises();
  expect(fetchMock.mock.calls.filter(([url]) => url === "/api/auth/me")).toHaveLength(2);
  expect(wrapper.text()).toContain("另一家工厂");
  expect(wrapper.text()).toContain("租户二会话");
  expect(wrapper.text()).not.toContain("生产分析会话");
  expect(wrapper.text()).not.toContain("第一家工厂的分析");
  expect(localStorage.getItem("forgeagent.selectedSessionId")).toBe("session-2");
  wrapper.unmount();
});

test("returning to a tab after its session is revoked clears tenant content", async () => {
  let revoked = false;
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url === "/api/auth/me") return revoked ? response({}, 401) : response(principal);
    if (url === "/api/health") return response({ status: "ok" });
    if (url === "/api/sessions") return response({ items: [session], next_cursor: null });
    if (url === "/api/sessions/session-1/runs") return response({ items: [], next_before_turn: null });
    throw new Error(`Unexpected request: ${url}`);
  }));
  const wrapper = mount(App);
  await flushPromises();
  expect(wrapper.text()).toContain("生产分析会话");

  revoked = true;
  window.dispatchEvent(new Event("focus"));
  await flushPromises();
  expect(wrapper.get("#login-heading").text()).toContain("登录工作台");
  expect(wrapper.text()).not.toContain("生产分析会话");
  expect(localStorage.getItem("forgeagent.selectedSessionId")).toBeNull();
  wrapper.unmount();
});

test("viewer sees tenant data without write controls", async () => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url === "/api/auth/me") return response({ ...principal, role: "viewer" });
    if (url === "/api/health") return response({ status: "ok" });
    if (url === "/api/sessions") return response({ items: [], next_cursor: null });
    throw new Error(`Unexpected request: ${url}`);
  }));
  const wrapper = mount(App);
  await flushPromises();
  expect(wrapper.text()).toContain("只读 · admin@example.test");
  expect(wrapper.find(".new-session").exists()).toBe(false);
  expect(wrapper.get("#prompt-input").attributes("disabled")).toBeDefined();
  expect(wrapper.find(".send-button").exists()).toBe(false);
  wrapper.unmount();
});

test("approver can decide a pending Run without session write controls", async () => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url === "/api/auth/me") return response({ ...principal, role: "approver" });
    if (url === "/api/health") return response({ status: "ok" });
    if (url === "/api/sessions") return response({ items: [session], next_cursor: null });
    if (url === "/api/sessions/session-1/runs") {
      return response({ items: [turn("run-1", 1, "waiting_approval")], next_before_turn: null });
    }
    if (url === "/api/runs/run-1") return response({
      ...detail("run-1", "waiting_approval", true),
      approval: { status: "pending", actor: null, comment: null, decided_at: null },
    });
    if (url === "/api/runs/run-1/audit?limit=20") return response({ items: [], next_before_id: null });
    if (url === "/api/runs/run-1/events/history?after_id=0") return response({ items: [], next_after_id: null });
    throw new Error(`Unexpected request: ${url}`);
  }));
  vi.stubGlobal("EventSource", FakeEventSource);
  const wrapper = mount(App);
  await flushPromises();
  expect(wrapper.text()).toContain("审批人 · admin@example.test");
  expect(wrapper.find(".new-session").exists()).toBe(false);
  expect(wrapper.get("#prompt-input").attributes("disabled")).toBeDefined();
  expect(wrapper.find(".send-button").exists()).toBe(false);
  expect(wrapper.find(".approval-accept").exists()).toBe(true);
  expect(wrapper.find(".approval-reject").exists()).toBe(true);
  wrapper.unmount();
});
