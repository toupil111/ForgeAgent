import { afterEach, expect, test, vi } from "vitest";
import { useRunAudit } from "./useRunAudit";

const event = (id: number, runId = "run-1") => ({
  id, run_id: runId, action: "report_generated", actor: null,
  details: { size_bytes: id, sha256: "a".repeat(64) },
  created_at: "2026-12-01T00:00:00Z",
});

function response(body: unknown, status = 200): Response {
  return { ok: status >= 200 && status < 300, status, json: async () => body } as Response;
}

afterEach(() => { vi.unstubAllGlobals(); });

test("loads the selected Run audit, older pages, and fresh records after refresh", async () => {
  let latestId = 3;
  const fetchMock = vi.fn(async (url: string) => {
    if (url === "/api/runs/run-1/audit?limit=20") {
      return response({ items: [event(latestId), event(latestId - 1)], next_before_id: latestId - 1 });
    }
    if (url === "/api/runs/run-1/audit?limit=20&before_id=2") {
      return response({ items: [event(1)], next_before_id: null });
    }
    throw new Error(`Unexpected request: ${url}`);
  });
  vi.stubGlobal("fetch", fetchMock);
  const audit = useRunAudit();

  await audit.selectRun("run-1");
  expect(audit.items.value.map((item) => item.id)).toEqual([3, 2]);
  expect(audit.nextBeforeId.value).toBe(2);
  await audit.loadMore();
  expect(audit.items.value.map((item) => item.id)).toEqual([3, 2, 1]);
  expect(audit.nextBeforeId.value).toBeNull();

  latestId = 4;
  await audit.refresh();
  expect(audit.items.value.map((item) => item.id)).toEqual([4, 3]);
  expect(audit.nextBeforeId.value).toBe(3);
  expect(fetchMock).toHaveBeenCalledWith(
    "/api/runs/run-1/audit?limit=20&before_id=2", expect.objectContaining({ signal: expect.any(AbortSignal) }),
  );
});

test("ignores a late audit response after switching Runs", async () => {
  let releaseOld: ((value: Response) => void) | undefined;
  const oldResponse = new Promise<Response>((resolve) => { releaseOld = resolve; });
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url === "/api/runs/run-1/audit?limit=20") return oldResponse;
    if (url === "/api/runs/run-2/audit?limit=20") {
      return response({ items: [event(7, "run-2")], next_before_id: null });
    }
    throw new Error(`Unexpected request: ${url}`);
  }));
  const audit = useRunAudit();

  const oldRequest = audit.selectRun("run-1");
  await audit.selectRun("run-2");
  releaseOld?.(response({ items: [event(9)], next_before_id: null }));
  await oldRequest;

  expect(audit.selectedRunId.value).toBe("run-2");
  expect(audit.items.value.map((item) => item.run_id)).toEqual(["run-2"]);
  expect(audit.loading.value).toBe(false);
  await audit.selectRun(null);
  expect(audit.items.value).toEqual([]);
});

test("shows a failed read and recovers with an empty audit state", async () => {
  let attempts = 0;
  vi.stubGlobal("fetch", vi.fn(async () => {
    attempts += 1;
    return attempts === 1
      ? response({}, 503)
      : response({ items: [], next_before_id: null });
  }));
  const audit = useRunAudit();

  await audit.selectRun("run-1");
  expect(audit.error.value).toContain("HTTP 503");
  await audit.refresh();
  expect(audit.error.value).toBe("");
  expect(audit.items.value).toEqual([]);
});
