import { flushPromises } from "@vue/test-utils";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { RunDetail, RunStatus } from "../api/runs";
import { useRunWorkspace } from "./useRunWorkspace";

const streams: FakeEventSource[] = [];

class FakeEventSource {
  readonly listeners = new Map<string, (event: MessageEvent) => void>();
  readonly close = vi.fn();
  onopen: ((event: Event) => void) | null = null;
  onerror: ((event: Event) => void) | null = null;

  constructor(readonly url: string) {
    streams.push(this);
  }

  addEventListener(kind: string, listener: (event: MessageEvent) => void): void {
    this.listeners.set(kind, listener);
  }

  emit(kind: string, id: number): void {
    const event = new MessageEvent(kind, {
      data: JSON.stringify({ id, kind, payload: {}, created_at: "2026-12-01T00:00:00Z" }),
    });
    this.listeners.get(kind)?.(event);
  }

  fail(): void {
    this.onerror?.(new Event("error"));
  }
}

function jsonResponse(body: unknown, status = 200): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  } as Response;
}

function completedRun(id: string) {
  return {
    id,
    prompt: "检查产线",
    status: "completed",
    result: "演示工具返回：检查产线",
    created_at: "2026-12-01T00:00:00Z",
    updated_at: "2026-12-01T00:00:01Z",
    model_provider: "demo",
    model_name: "manufacturing-demo",
    prompt_version: "demo-rules-v1",
    steps: [
      { sequence: 1, kind: "tool", status: "completed", payload: {}, created_at: "2026-12-01T00:00:00Z" },
      { sequence: 2, kind: "model", status: "completed", payload: {}, created_at: "2026-12-01T00:00:01Z" },
    ],
  };
}

function analysisRun(id: string, found: boolean, status: RunStatus = "completed"): RunDetail {
  return {
    ...completedRun(id),
    prompt: "生产分析 2026-12-01 A",
    status,
    steps: [
      {
        sequence: 1,
        kind: "tool",
        status: "completed",
        payload: { name: "manufacturing_daily_analysis", result: { found } },
        created_at: "2026-12-01T00:00:00Z",
      },
    ],
  };
}

beforeEach(() => {
  streams.length = 0;
  vi.stubGlobal("EventSource", FakeEventSource);
});

afterEach(() => {
  vi.unstubAllGlobals();
});

test("offers a report only for the current completed analysis Run with data", () => {
  const workspace = useRunWorkspace();
  workspace.activeRunId.value = "run-1";

  workspace.status.value = "running";
  workspace.run.value = analysisRun("run-1", true, "running");
  expect(workspace.reportUrl.value).toBeNull();
  workspace.status.value = "waiting_approval";
  workspace.run.value = {
    ...analysisRun("run-1", true, "waiting_approval"),
    approval: { status: "pending", actor: null, comment: null, decided_at: null },
  };
  expect(workspace.reportUrl.value).toBeNull();
  expect(workspace.canDecideApproval.value).toBe(true);
  expect(workspace.canCancel.value).toBe(true);
  workspace.status.value = "completed";
  workspace.run.value = analysisRun("run-2", true);
  expect(workspace.reportUrl.value).toBeNull();
  workspace.run.value = analysisRun("run-1", true);
  expect(workspace.reportUrl.value).toBe("/api/runs/run-1/report.xlsx");
  expect(workspace.reportHasNoData.value).toBe(false);

  workspace.run.value = analysisRun("run-1", false);
  expect(workspace.reportUrl.value).toBeNull();
  expect(workspace.reportHasNoData.value).toBe(true);
  workspace.run.value = completedRun("run-1") as RunDetail;
  expect(workspace.reportUrl.value).toBeNull();
  expect(workspace.reportHasNoData.value).toBe(false);
});

test("keeps the event stream open while waiting and resumes after one approval decision", async () => {
  let currentRun: RunDetail = {
    ...analysisRun("run-approval", true, "waiting_approval"),
    approval: { status: "pending", actor: null, comment: null, decided_at: null },
  };
  let releaseApproval: ((response: Response) => void) | undefined;
  const approvalResponse = new Promise<Response>((resolve) => { releaseApproval = resolve; });
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    if (url === "/api/runs") return jsonResponse({ id: "run-approval", status: "queued" }, 202);
    if (url === "/api/runs/run-approval") return jsonResponse(currentRun);
    if (url === "/api/runs/run-approval/approval" && init?.method === "POST") {
      return approvalResponse;
    }
    throw new Error(`Unexpected request: ${url}`);
  });
  vi.stubGlobal("fetch", fetchMock);
  const workspace = useRunWorkspace();
  workspace.prompt.value = "生产分析 2026-12-01 A";
  await workspace.submit();
  streams[0].emit("approval_requested", 3);
  await flushPromises();

  expect(workspace.status.value).toBe("waiting_approval");
  expect(workspace.canDecideApproval.value).toBe(true);
  expect(streams[0].close).not.toHaveBeenCalled();
  expect(workspace.reportUrl.value).toBeNull();

  const firstDecision = workspace.decideApproval("approved");
  expect(workspace.decidingApproval.value).toBe(true);
  await workspace.decideApproval("rejected");
  expect(fetchMock.mock.calls.filter(([url]) => url === "/api/runs/run-approval/approval")).toHaveLength(1);
  currentRun = {
    ...currentRun,
    status: "queued",
    approval: {
      status: "approved", actor: "local-demo-reviewer", comment: null,
      decided_at: "2026-12-01T00:00:02Z",
    },
  };
  releaseApproval?.(jsonResponse({ accepted: true, status: "queued", decision: "approved" }));
  await firstDecision;
  expect(workspace.status.value).toBe("queued");
  expect(streams[0].close).not.toHaveBeenCalled();
  expect(fetchMock).toHaveBeenCalledWith(
    "/api/runs/run-approval/approval",
    expect.objectContaining({ body: JSON.stringify({ decision: "approved" }) }),
  );

  currentRun = { ...currentRun, status: "completed" };
  streams[0].emit("run_completed", 5);
  await flushPromises();
  expect(workspace.status.value).toBe("completed");
  expect(workspace.reportUrl.value).toBe("/api/runs/run-approval/report.xlsx");
  expect(streams[0].close).toHaveBeenCalledOnce();
});

test("a delayed approval response cannot replace an observed terminal state", async () => {
  let currentRun: RunDetail = {
    ...analysisRun("run-fast", true, "waiting_approval"),
    approval: { status: "pending", actor: null, comment: null, decided_at: null },
  };
  let releaseApproval: ((response: Response) => void) | undefined;
  const approvalResponse = new Promise<Response>((resolve) => { releaseApproval = resolve; });
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url === "/api/runs") return jsonResponse({ id: "run-fast", status: "queued" }, 202);
    if (url === "/api/runs/run-fast") {
      if (currentRun.status === "completed") throw new Error("temporary read failure");
      return jsonResponse(currentRun);
    }
    if (url === "/api/runs/run-fast/approval") return approvalResponse;
    throw new Error(`Unexpected request: ${url}`);
  }));
  const workspace = useRunWorkspace();
  workspace.prompt.value = "生产分析 2026-12-01 A";
  await workspace.submit();
  streams[0].emit("approval_requested", 3);
  await flushPromises();

  const decision = workspace.decideApproval("approved");
  currentRun = { ...currentRun, status: "completed" };
  streams[0].emit("run_completed", 5);
  await flushPromises();
  releaseApproval?.(jsonResponse({ accepted: true, status: "queued", decision: "approved" }));
  await decision;

  expect(workspace.status.value).toBe("completed");
  expect(streams[0].close).toHaveBeenCalledOnce();
});

test("refreshes the authoritative state after an approval conflict", async () => {
  let currentRun: RunDetail = {
    ...analysisRun("run-conflict", true, "waiting_approval"),
    approval: { status: "pending", actor: null, comment: null, decided_at: null },
  };
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url === "/api/runs") return jsonResponse({ id: "run-conflict", status: "queued" }, 202);
    if (url === "/api/runs/run-conflict") return jsonResponse(currentRun);
    if (url === "/api/runs/run-conflict/approval") {
      currentRun = { ...currentRun, status: "rejected" };
      return jsonResponse({}, 409);
    }
    throw new Error(`Unexpected request: ${url}`);
  }));
  const workspace = useRunWorkspace();
  workspace.prompt.value = "生产分析 2026-12-01 A";
  await workspace.submit();
  streams[0].emit("approval_requested", 3);
  await flushPromises();

  await workspace.decideApproval("approved");
  expect(workspace.status.value).toBe("rejected");
  expect(workspace.error.value).toContain("审批状态已变化");
  expect(workspace.canDecideApproval.value).toBe(false);
  expect(streams[0].close).toHaveBeenCalledOnce();
});

test("submits a Run, receives named events, and loads the final server result", async () => {
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    if (url === "/api/runs" && init?.method === "POST") {
      return jsonResponse({ id: "run-1", status: "queued" }, 202);
    }
    if (url === "/api/runs/run-1") return jsonResponse(completedRun("run-1"));
    throw new Error(`Unexpected request: ${url}`);
  });
  vi.stubGlobal("fetch", fetchMock);
  const workspace = useRunWorkspace();
  workspace.prompt.value = "  检查产线  ";

  await workspace.submit();

  expect(fetchMock).toHaveBeenCalledWith(
    "/api/runs",
    expect.objectContaining({ method: "POST", body: JSON.stringify({ prompt: "检查产线", model: "demo" }) }),
  );
  expect(workspace.activePrompt.value).toBe("检查产线");
  expect(workspace.status.value).toBe("queued");
  expect(streams[0].url).toBe("/api/runs/run-1/events");
  expect(streams[0].listeners.has("run_completed")).toBe(true);

  streams[0].emit("run_queued", 10);
  streams[0].emit("run_started", 11);
  streams[0].emit("run_started", 11); // 断线续传时，同一个事件不应重复展示。
  streams[0].emit("step_recorded", 12);
  expect(workspace.status.value).toBe("running");
  streams[0].emit("run_completed", 13);
  await flushPromises();

  expect(streams[0].close).toHaveBeenCalledOnce();
  expect(workspace.events.value.map((event) => event.id)).toEqual([10, 11, 12, 13]);
  expect(workspace.status.value).toBe("completed");
  expect(workspace.run.value?.result).toBe("演示工具返回：检查产线");
  expect(workspace.run.value?.steps).toHaveLength(2);
});

test("uses the server status when cancellation loses the race to completion", async () => {
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (url === "/api/runs") return jsonResponse({ id: "run-2", status: "queued" }, 202);
    if (url === "/api/runs/run-2/cancel" && init?.method === "POST") {
      return jsonResponse({ cancelled: false, status: "completed" });
    }
    if (url === "/api/runs/run-2") return jsonResponse(completedRun("run-2"));
    throw new Error(`Unexpected request: ${url}`);
  }));
  const workspace = useRunWorkspace();
  workspace.prompt.value = "检查产线";
  await workspace.submit();
  expect(workspace.canCancel.value).toBe(true);

  await workspace.cancel();

  expect(workspace.status.value).toBe("completed");
  expect(workspace.run.value?.status).toBe("completed");
  expect(workspace.canCancel.value).toBe(false);
  expect(streams[0].close).toHaveBeenCalledOnce();
});

test.each([
  [422, "输入未通过校验"],
  [503, "任务服务暂不可用"],
])("shows a recoverable error for POST HTTP %i", async (status, message) => {
  vi.stubGlobal("fetch", vi.fn(async () => jsonResponse({}, status)));
  const workspace = useRunWorkspace();
  workspace.prompt.value = "检查产线";

  await workspace.submit();

  expect(workspace.error.value).toContain(message);
  expect(workspace.activeRunId.value).toBeNull();
  expect(workspace.prompt.value).toBe("检查产线");
  expect(workspace.canSubmit.value).toBe(true);
  expect(streams).toHaveLength(0);
});

test("recovers a completed Run after an SSE connection error", async () => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url === "/api/runs") return jsonResponse({ id: "run-3", status: "queued" }, 202);
    if (url === "/api/runs/run-3") return jsonResponse(completedRun("run-3"));
    throw new Error(`Unexpected request: ${url}`);
  }));
  const workspace = useRunWorkspace();
  workspace.prompt.value = "检查产线";
  await workspace.submit();

  streams[0].fail();
  expect(workspace.streamStatus.value).toBe("reconnecting");
  await flushPromises();

  expect(workspace.status.value).toBe("completed");
  expect(workspace.run.value?.result).toBe("演示工具返回：检查产线");
  expect(streams[0].close).toHaveBeenCalledOnce();
});

test("ignores old Run events after another submission and closes the current stream on dispose", async () => {
  let nextId = 0;
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url === "/api/runs") {
      nextId += 1;
      return jsonResponse({ id: `run-${nextId}`, status: "queued" }, 202);
    }
    if (url === "/api/runs/run-1") return jsonResponse(completedRun("run-1"));
    throw new Error(`Unexpected request: ${url}`);
  }));
  const workspace = useRunWorkspace();
  workspace.prompt.value = "第一次";
  await workspace.submit();
  streams[0].emit("run_completed", 1);
  await flushPromises();

  workspace.prompt.value = "第二次";
  await workspace.submit();
  streams[0].emit("run_cancelled", 2);
  expect(workspace.activeRunId.value).toBe("run-2");
  expect(workspace.status.value).toBe("queued");
  expect(workspace.events.value).toEqual([]);

  workspace.dispose();
  expect(streams[1].close).toHaveBeenCalledOnce();
  streams[1].emit("run_started", 3);
  expect(workspace.status.value).toBe("queued");
});

test("backfills a terminal event written between history loading and SSE delivery", async () => {
  let historyReads = 0;
  let runReads = 0;
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url === "/api/runs/run-gap") {
      runReads += 1;
      return jsonResponse({ ...completedRun("run-gap"), status: runReads === 1 ? "queued" : "completed" });
    }
    if (url === "/api/runs/run-gap/events/history?after_id=0") {
      historyReads += 1;
      return jsonResponse({
        items: historyReads === 1 ? [] : [{ id: 7, kind: "run_completed", payload: {}, created_at: "2026-12-01T00:00:02Z" }],
        next_after_id: null,
      });
    }
    throw new Error(`Unexpected request: ${url}`);
  }));
  const workspace = useRunWorkspace();
  await workspace.selectRun("run-gap");

  expect(workspace.status.value).toBe("completed");
  expect(workspace.events.value.map((item) => item.id)).toEqual([7]);
  expect(streams[0].close).toHaveBeenCalledOnce();
  workspace.dispose();
});

test("a delayed terminal backfill error cannot appear in another selected Run", async () => {
  let rejectOldHistory: ((reason?: unknown) => void) | undefined;
  const oldHistory = new Promise<Response>((_resolve, reject) => { rejectOldHistory = reject; });
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url === "/api/runs") return jsonResponse({ id: "run-old", status: "queued" }, 202);
    if (url === "/api/runs/run-old") throw new Error("old Run read failed");
    if (url === "/api/runs/run-old/events/history?after_id=2") return oldHistory;
    if (url === "/api/runs/run-new") return jsonResponse(completedRun("run-new"));
    if (url === "/api/runs/run-new/events/history?after_id=0") {
      return jsonResponse({ items: [], next_after_id: null });
    }
    throw new Error(`Unexpected request: ${url}`);
  }));
  const workspace = useRunWorkspace();
  workspace.prompt.value = "第一次";
  await workspace.submit();
  streams[0].emit("run_completed", 2);
  await flushPromises();

  await workspace.selectRun("run-new");
  rejectOldHistory?.(new Error("old history failed"));
  await flushPromises();
  expect(workspace.activeRunId.value).toBe("run-new");
  expect(workspace.error.value).toBe("");
  workspace.dispose();
});
