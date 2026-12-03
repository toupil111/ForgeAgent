import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, expect, test, vi } from "vitest";
import OperationsView from "./OperationsView.vue";

const response = (body: unknown, status = 200) => ({
  ok: status >= 200 && status < 300, status, json: async () => body,
}) as Response;
const approval = (id: string, state = "pending") => ({
  run_id: id, session_id: "session-1", turn_index: 1, prompt: "生产分析 2026-12-01 A",
  status: state === "pending" ? "waiting_approval" : "completed", approval_status: state,
  actor: null, created_at: "2026-12-01T00:00:00Z", updated_at: "2026-12-01T00:00:01Z", decided_at: null,
});
const runDetail = (state: "pending" | "approved") => ({
  id: "run-1", session_id: "session-1", turn_index: 1, prompt: "生产分析 2026-12-01 A",
  status: state === "pending" ? "waiting_approval" : "queued", result: null,
  created_at: "2026-12-01T00:00:00Z", updated_at: "2026-12-01T00:00:01Z",
  approval: { status: state, actor: null, comment: null, decided_at: null },
  steps: [
    { sequence: 1, kind: "tool", status: "completed", payload: { name: "manufacturing_daily_analysis", result: { actual: 170 } }, created_at: "2026-12-01T00:00:00Z" },
    { sequence: 2, kind: "model", status: "completed", payload: { answer: "实际产量 170，等待审批。" }, created_at: "2026-12-01T00:00:01Z" },
  ],
});

afterEach(() => vi.unstubAllGlobals());

test("requires a fresh Run detail before allowing a global approval decision", async () => {
  let decisionRecorded = false;
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    if (url.startsWith("/api/operations/approvals?")) {
      return response({ items: decisionRecorded ? [] : [approval("run-1")], next_cursor: null });
    }
    if (url === "/api/runs/run-1") return response(runDetail(decisionRecorded ? "approved" : "pending"));
    if (url === "/api/runs/run-1/approval" && init?.method === "POST") {
      decisionRecorded = true;
      return response({ accepted: true, status: "queued", decision: "approved" }, 202);
    }
    throw new Error(`Unexpected request: ${url}`);
  });
  vi.stubGlobal("fetch", fetchMock);
  const wrapper = mount(OperationsView, { props: { view: "approvals", canApprove: true } });
  await flushPromises();

  expect(fetchMock).toHaveBeenCalledWith("/api/operations/approvals?status=pending&limit=20", expect.anything());
  expect(wrapper.find(".review-actions").exists()).toBe(false);
  await wrapper.get(".record-action").trigger("click");
  await flushPromises();
  expect(wrapper.text()).toContain("实际产量 170，等待审批");
  expect(wrapper.text()).toContain("manufacturing_daily_analysis");
  await wrapper.get(".review-actions .approve").trigger("click");
  await flushPromises();

  expect(fetchMock).toHaveBeenCalledWith("/api/runs/run-1/approval", expect.objectContaining({
    method: "POST", body: JSON.stringify({ decision: "approved" }),
  }));
  expect(wrapper.text()).toContain("批准已记录");
  expect(wrapper.find(".review-actions").exists()).toBe(false);
  expect(wrapper.text()).toContain("当前没有待处理审批");
  wrapper.unmount();
});

test("a read-only reviewer can inspect approval evidence without decision controls", async () => {
  const fetchMock = vi.fn(async (url: string) => {
    if (url.startsWith("/api/operations/approvals?")) {
      return response({ items: [approval("run-1")], next_cursor: null });
    }
    if (url === "/api/runs/run-1") return response(runDetail("pending"));
    throw new Error(`Unexpected request: ${url}`);
  });
  vi.stubGlobal("fetch", fetchMock);
  const wrapper = mount(OperationsView, { props: { view: "approvals", canApprove: false } });
  await flushPromises();
  await wrapper.get(".record-action").trigger("click");
  await flushPromises();
  expect(wrapper.text()).toContain("实际产量 170，等待审批");
  expect(wrapper.find(".review-actions").exists()).toBe(false);
  expect(fetchMock.mock.calls.some(([url]) => url === "/api/runs/run-1/approval")).toBe(false);
  wrapper.unmount();
});

test("filters before pagination and keeps previous records when a later page fails", async () => {
  const fetchMock = vi.fn(async (url: string) => {
    if (url.includes("status=pending")) return response({ items: [approval("run-1")], next_cursor: null });
    if (url.includes("status=all") && !url.includes("cursor=")) {
      return response({ items: [approval("run-1")], next_cursor: "page-2" });
    }
    if (url.includes("cursor=page-2")) throw new Error("temporary outage");
    throw new Error(`Unexpected request: ${url}`);
  });
  vi.stubGlobal("fetch", fetchMock);
  const wrapper = mount(OperationsView, { props: { view: "approvals", canApprove: true } });
  await flushPromises();
  await wrapper.findAll(".filter-bar button")[4].trigger("click");
  await flushPromises();
  await wrapper.get(".load-more").trigger("click");
  await flushPromises();

  expect(fetchMock).toHaveBeenCalledWith("/api/operations/approvals?status=all&limit=20&cursor=page-2", expect.anything());
  expect(wrapper.findAll(".record-row")).toHaveLength(1);
  expect(wrapper.text()).toContain("连接失败，请检查 API 和网络后重试");
  wrapper.unmount();
});

test("reports expose only same-origin Run downloads", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => response({
    items: [
      { ...approval("run-1", "approved"), status: "completed", production_date: "2026-12-01", line_id: "A", download_url: "/api/runs/run-1/report.xlsx" },
      { ...approval("run-2", "approved"), status: "completed", production_date: "2026-12-01", line_id: "B", download_url: "https://example.com/report.xlsx" },
    ], next_cursor: null,
  })));
  const wrapper = mount(OperationsView, { props: { view: "reports", canApprove: true } });
  await flushPromises();

  expect(wrapper.findAll(".report-row .record-action")).toHaveLength(1);
  expect(wrapper.get(".report-row .record-action").text()).toContain("下载 Excel");
  expect(wrapper.text()).toContain("下载地址无效");
  wrapper.unmount();
});

test("catalog shows server-declared capabilities as read-only details", async () => {
  const fetchMock = vi.fn(async () => response({
    agents: [{ id: "manufacturing-demo", name: "生产演示 Agent", description: "固定命令演示", model_mode: "demo", status: "active" }],
    tools: [{ name: "manufacturing_daily_analysis", description: "只读日报分析", read_only: true, input_schema: { type: "object" } }],
  }));
  vi.stubGlobal("fetch", fetchMock);
  const wrapper = mount(OperationsView, { props: { view: "catalog", canApprove: true } });
  await flushPromises();

  expect(fetchMock).toHaveBeenCalledWith("/api/operations/catalog", expect.anything());
  expect(wrapper.text()).toContain("生产演示 Agent");
  expect(wrapper.text()).toContain("正式配置变更、发布和授权需在后续治理阶段实现");
  expect(wrapper.find(".tool-row pre").text()).toContain('"type": "object"');
  expect(wrapper.find("input").exists()).toBe(false);
  wrapper.unmount();
});

test("retries a failed later report page without discarding the first page", async () => {
  let laterAttempts = 0;
  const fetchMock = vi.fn(async (url: string) => {
    if (url === "/api/operations/reports?limit=20") return response({ items: [
      { ...approval("run-1", "approved"), status: "completed", production_date: "2026-12-01", line_id: "A", download_url: "/api/runs/run-1/report.xlsx" },
    ], next_cursor: "next" });
    if (url === "/api/operations/reports?limit=20&cursor=next") {
      laterAttempts += 1;
      if (laterAttempts === 1) throw new Error("temporary outage");
      return response({ items: [
        { ...approval("run-2", "approved"), status: "completed", production_date: "2026-12-01", line_id: "B", download_url: "/api/runs/run-2/report.xlsx" },
      ], next_cursor: null });
    }
    throw new Error(`Unexpected request: ${url}`);
  });
  vi.stubGlobal("fetch", fetchMock);
  const wrapper = mount(OperationsView, { props: { view: "reports", canApprove: true } });
  await flushPromises();
  await wrapper.get(".load-more").trigger("click");
  await flushPromises();
  expect(wrapper.findAll(".report-row")).toHaveLength(1);
  await wrapper.get(".state-error button").trigger("click");
  await flushPromises();
  expect(wrapper.findAll(".report-row")).toHaveLength(2);
  expect(laterAttempts).toBe(2);
  wrapper.unmount();
});
