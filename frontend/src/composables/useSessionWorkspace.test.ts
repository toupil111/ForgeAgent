import { flushPromises } from "@vue/test-utils";
import { afterEach, expect, test, vi } from "vitest";
import { useSessionWorkspace } from "./useSessionWorkspace";

const response = (body: unknown, status = 200) => ({
  ok: status >= 200 && status < 300, status, json: async () => body,
}) as Response;
const session = (id: string) => ({
  id, title: `会话 ${id}`, created_at: "2026-12-01T00:00:00Z", updated_at: "2026-12-01T00:00:00Z",
});
const turn = (id: string, index: number, status: string) => ({
  id, prompt: `输入 ${id}`, status, result: status === "completed" ? `回答 ${id}` : null,
  turn_index: index, approval_status: null,
  created_at: "2026-12-01T00:00:00Z", updated_at: "2026-12-01T00:00:01Z",
});
const detail = (sessionId: string, id: string, index: number, status: string) => ({
  ...turn(id, index, status), session_id: sessionId, steps: [], approval: null,
});
const event = (id: number, kind = "run_started") => ({ id, kind, payload: {}, created_at: "2026-12-01T00:00:00Z" });

class FakeEventSource {
  static streams: FakeEventSource[] = [];
  readonly listeners = new Map<string, (event: MessageEvent) => void>();
  readonly close = vi.fn();
  onopen: ((event: Event) => void) | null = null;
  onerror: ((event: Event) => void) | null = null;
  constructor(readonly url: string) { FakeEventSource.streams.push(this); }
  addEventListener(kind: string, listener: (event: MessageEvent) => void): void { this.listeners.set(kind, listener); }
  emit(item: ReturnType<typeof event>): void {
    this.listeners.get(item.kind)?.(new MessageEvent(item.kind, { data: JSON.stringify(item) }));
  }
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
  localStorage.clear();
  FakeEventSource.streams.length = 0;
});

test("restores the selected session after refresh", async () => {
  localStorage.setItem("forgeagent.selectedSessionId", "session-b");
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url === "/api/health") return response({ status: "ok" });
    if (url === "/api/sessions") return response({ items: [session("session-a"), session("session-b")], next_cursor: null });
    if (url === "/api/sessions/session-b/runs") return response({ items: [turn("run-b", 1, "completed")], next_before_turn: null });
    if (url === "/api/runs/run-b") return response(detail("session-b", "run-b", 1, "completed"));
    if (url === "/api/runs/run-b/events/history?after_id=0") return response({ items: [event(8, "run_completed")], next_after_id: null });
    throw new Error(`Unexpected request: ${url}`);
  }));
  const workspace = useSessionWorkspace();
  await workspace.initialize();

  expect(workspace.selectedSessionId.value).toBe("session-b");
  expect(workspace.runWorkspace.activeRunId.value).toBe("run-b");
  expect(workspace.runWorkspace.events.value.map((item) => item.id)).toEqual([8]);
  workspace.dispose();
});

test("ignores a delayed old Run response after switching sessions", async () => {
  let releaseOld: ((value: Response) => void) | undefined;
  const oldRun = new Promise<Response>((resolve) => { releaseOld = resolve; });
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url === "/api/sessions/session-a/runs") return response({ items: [turn("run-a", 1, "queued")], next_before_turn: null });
    if (url === "/api/sessions/session-b/runs") return response({ items: [turn("run-b", 1, "completed")], next_before_turn: null });
    if (url === "/api/runs/run-a") return oldRun;
    if (url === "/api/runs/run-b") return response(detail("session-b", "run-b", 1, "completed"));
    if (url === "/api/runs/run-b/events/history?after_id=0") return response({ items: [], next_after_id: null });
    throw new Error(`Unexpected request: ${url}`);
  }));
  const workspace = useSessionWorkspace();
  const first = workspace.selectSession("session-a");
  await flushPromises();
  expect(workspace.runWorkspace.activeRunId.value).toBe("run-a");
  await workspace.selectSession("session-b");
  releaseOld?.(response(detail("session-a", "run-a", 1, "queued")));
  await first;

  expect(workspace.selectedSessionId.value).toBe("session-b");
  expect(workspace.runWorkspace.activeRunId.value).toBe("run-b");
  expect(workspace.runWorkspace.run.value?.id).toBe("run-b");
  workspace.dispose();
});

test("deduplicates persisted and SSE events and closes the old stream on selection change", async () => {
  vi.stubGlobal("EventSource", FakeEventSource);
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url === "/api/sessions/session-a/runs") return response({ items: [turn("run-a", 1, "queued")], next_before_turn: null });
    if (url === "/api/sessions/session-b/runs") return response({ items: [turn("run-b", 1, "completed")], next_before_turn: null });
    if (url === "/api/runs/run-a") return response(detail("session-a", "run-a", 1, "queued"));
    if (url === "/api/runs/run-b") return response(detail("session-b", "run-b", 1, "completed"));
    if (url === "/api/runs/run-a/events/history?after_id=0") return response({ items: [event(1, "run_queued"), event(2)], next_after_id: null });
    if (url === "/api/runs/run-b/events/history?after_id=0") return response({ items: [event(10, "run_completed")], next_after_id: null });
    throw new Error(`Unexpected request: ${url}`);
  }));
  const workspace = useSessionWorkspace();
  await workspace.selectSession("session-a");
  expect(FakeEventSource.streams[0].url).toBe("/api/runs/run-a/events");
  FakeEventSource.streams[0].emit(event(2));
  FakeEventSource.streams[0].emit(event(3, "step_recorded"));
  expect(workspace.runWorkspace.events.value.map((item) => item.id)).toEqual([1, 2, 3]);

  await workspace.selectSession("session-b");
  FakeEventSource.streams[0].emit(event(4, "run_started"));
  expect(FakeEventSource.streams[0].close).toHaveBeenCalled();
  expect(workspace.runWorkspace.activeRunId.value).toBe("run-b");
  expect(workspace.runWorkspace.events.value.map((item) => item.id)).toEqual([10]);
  workspace.dispose();
});

test("keeps polling the active latest turn while viewing an older completed turn", async () => {
  vi.useFakeTimers();
  let latestStatus = "running";
  vi.stubGlobal("EventSource", FakeEventSource);
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url === "/api/sessions/session-a/runs") {
      return response({ items: [turn("run-new", 2, latestStatus), turn("run-old", 1, "completed")], next_before_turn: null });
    }
    if (url === "/api/runs/run-new") return response(detail("session-a", "run-new", 2, latestStatus));
    if (url === "/api/runs/run-old") return response(detail("session-a", "run-old", 1, "completed"));
    if (url === "/api/runs/run-new/events/history?after_id=0" || url === "/api/runs/run-old/events/history?after_id=0") {
      return response({ items: [], next_after_id: null });
    }
    if (url === "/api/sessions") return response({ items: [session("session-a")], next_cursor: null });
    throw new Error(`Unexpected request: ${url}`);
  }));
  const workspace = useSessionWorkspace();
  await workspace.selectSession("session-a");
  await workspace.selectTurn("run-old");
  expect(workspace.canSend.value).toBe(false);
  expect(FakeEventSource.streams[0].close).toHaveBeenCalled();

  latestStatus = "completed";
  await vi.advanceTimersByTimeAsync(3000);
  await flushPromises();
  expect(workspace.runWorkspace.activeRunId.value).toBe("run-old");
  expect(workspace.activeTurn.value).toBeNull();
  workspace.runWorkspace.prompt.value = "下一轮";
  expect(workspace.canSend.value).toBe(true);
  workspace.dispose();
});

test("a late create-session response does not replace a newer selection", async () => {
  let releaseCreate: ((value: Response) => void) | undefined;
  const createResponse = new Promise<Response>((resolve) => { releaseCreate = resolve; });
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (url === "/api/sessions" && init?.method === "POST") return createResponse;
    if (url === "/api/sessions/session-b/runs") return response({ items: [], next_before_turn: null });
    throw new Error(`Unexpected request: ${url}`);
  }));
  const workspace = useSessionWorkspace();
  const creating = workspace.startSession();
  await workspace.selectSession("session-b");
  releaseCreate?.(response(session("session-new"), 201));
  await creating;

  expect(workspace.selectedSessionId.value).toBe("session-b");
  expect(workspace.sessions.value.some((item) => item.id === "session-new")).toBe(true);
  workspace.dispose();
});

test("reuses one client turn ID after a failed POST retry", async () => {
  const sentIds: string[] = [];
  let attempts = 0;
  vi.stubGlobal("EventSource", FakeEventSource);
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (url === "/api/sessions/session-a/runs" && init?.method === "POST") {
      attempts += 1;
      sentIds.push((JSON.parse(init.body as string) as { client_turn_id: string }).client_turn_id);
      if (attempts === 1) throw new Error("network lost after submit");
      return response({ id: "run-a", session_id: "session-a", turn_index: 1, status: "queued" }, 202);
    }
    if (url === "/api/sessions/session-a/runs") {
      return response({ items: attempts === 2 ? [turn("run-a", 1, "queued")] : [], next_before_turn: null });
    }
    if (url === "/api/runs/run-a") return response(detail("session-a", "run-a", 1, "queued"));
    if (url === "/api/runs/run-a/events/history?after_id=0") return response({ items: [event(1, "run_queued")], next_after_id: null });
    if (url === "/api/sessions") return response({ items: [session("session-a")], next_cursor: null });
    throw new Error(`Unexpected request: ${url}`);
  }));
  const workspace = useSessionWorkspace();
  await workspace.selectSession("session-a");
  workspace.runWorkspace.prompt.value = "生产分析 2026-12-01 A";
  await workspace.send();
  expect(workspace.runWorkspace.prompt.value).toBe("生产分析 2026-12-01 A");
  await workspace.send();

  expect(sentIds).toHaveLength(2);
  expect(sentIds[0]).toBe(sentIds[1]);
  expect(workspace.runWorkspace.activeRunId.value).toBe("run-a");
  workspace.dispose();
});

test("changing the model after an uncertain POST uses a new client turn ID", async () => {
  const requests: { client_turn_id: string; model: string }[] = [];
  vi.stubGlobal("EventSource", FakeEventSource);
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (url === "/api/runs/model-options") return response({ options: [
      { id: "demo", label: "规则演示模型", external: false, disclosure: null },
      { id: "deepseek-flash", label: "DeepSeek Flash", external: true, disclosure: "发送给 DeepSeek" },
    ] });
    if (url === "/api/sessions/session-a/runs" && init?.method === "POST") {
      requests.push(JSON.parse(init.body as string) as { client_turn_id: string; model: string });
      if (requests.length === 1) throw new Error("network lost after submit");
      return response({ id: "run-flash", session_id: "session-a", turn_index: 1, status: "queued" }, 202);
    }
    if (url === "/api/sessions/session-a/runs") return response({
      items: requests.length === 2 ? [turn("run-flash", 1, "queued")] : [], next_before_turn: null,
    });
    if (url === "/api/runs/run-flash") return response({
      ...detail("session-a", "run-flash", 1, "queued"),
      model_provider: "deepseek", model_name: "deepseek-flash", prompt_version: "m5.4-v1",
    });
    if (url === "/api/runs/run-flash/events/history?after_id=0") return response({ items: [], next_after_id: null });
    if (url === "/api/sessions") return response({ items: [session("session-a")], next_cursor: null });
    throw new Error(`Unexpected request: ${url}`);
  }));
  const workspace = useSessionWorkspace();
  await workspace.runWorkspace.loadModelOptions();
  await workspace.selectSession("session-a");
  workspace.runWorkspace.prompt.value = "生产分析 2026-12-01 A";
  await workspace.send();
  workspace.runWorkspace.modelChoice.value = "deepseek-flash";
  await workspace.send();

  expect(requests.map((item) => item.model)).toEqual(["demo", "deepseek-flash"]);
  expect(requests[0].client_turn_id).not.toBe(requests[1].client_turn_id);
  expect(workspace.runWorkspace.run.value?.model_name).toBe("deepseek-flash");
  workspace.dispose();
});

test("refreshing latest status preserves already loaded older turns and its pagination cursor", async () => {
  let latestStatus = "running";
  vi.stubGlobal("EventSource", FakeEventSource);
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url === "/api/sessions/session-a/runs") return response({
      items: [turn("run-3", 3, latestStatus), turn("run-2", 2, "completed")], next_before_turn: 2,
    });
    if (url === "/api/sessions/session-a/runs?before_turn=2") return response({
      items: [turn("run-1", 1, "completed")], next_before_turn: null,
    });
    if (url === "/api/runs/run-3") return response(detail("session-a", "run-3", 3, latestStatus));
    if (url === "/api/runs/run-3/events/history?after_id=0") return response({ items: [], next_after_id: null });
    if (url === "/api/sessions") return response({ items: [session("session-a")], next_cursor: null });
    throw new Error(`Unexpected request: ${url}`);
  }));
  const workspace = useSessionWorkspace();
  await workspace.selectSession("session-a");
  await workspace.loadOlderTurns();
  expect(workspace.turns.value.map((item) => item.id)).toEqual(["run-1", "run-2", "run-3"]);
  expect(workspace.nextBeforeTurn.value).toBeNull();

  latestStatus = "completed";
  await workspace.refreshTurns();
  expect(workspace.turns.value.map((item) => item.id)).toEqual(["run-1", "run-2", "run-3"]);
  expect(workspace.turns.value.at(-1)?.status).toBe("completed");
  expect(workspace.nextBeforeTurn.value).toBeNull();
  workspace.dispose();
});
