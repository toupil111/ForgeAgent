import { afterEach, expect, test, vi } from "vitest";
import { authPrincipal, clearAuth, login } from "./auth";
import { downloadRunReport, getRun, submitApproval } from "./runs";
import { createSession } from "./sessions";

const response = (body: unknown, status = 200) => ({
  ok: status >= 200 && status < 300, status, json: async () => body,
}) as Response;

const principal = { user_id: "user-1", email: "operator@example.test", tenant_id: "tenant-1",
  tenant_name: "工厂 A", role: "admin", csrf_token: "csrf-1", auth_method: "local" };

afterEach(() => {
  clearAuth();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  localStorage.clear();
});

test("authenticated mutations send the in-memory CSRF token", async () => {
  const fetchMock = vi.fn(async (url: string) => {
    if (url === "/api/auth/login") return response(principal);
    if (url === "/api/sessions") return response({ id: "session-1" }, 201);
    if (url === "/api/runs/run-1/approval") return response({ accepted: true, status: "queued", decision: "approved" }, 202);
    throw new Error(`Unexpected request: ${url}`);
  });
  vi.stubGlobal("fetch", fetchMock);
  await login(principal.email, "local-password");
  await createSession();
  await submitApproval("run-1", "approved");

  expect(fetchMock).toHaveBeenCalledWith("/api/sessions", expect.objectContaining({
    method: "POST", credentials: "same-origin",
    headers: { "Content-Type": "application/json", "X-CSRF-Token": "csrf-1" },
  }));
  expect(fetchMock).toHaveBeenCalledWith("/api/runs/run-1/approval", expect.objectContaining({
    method: "POST", headers: { "Content-Type": "application/json", "X-CSRF-Token": "csrf-1" },
  }));
});

test("a delayed 401 from an old account does not clear a newer login", async () => {
  let releaseOldRequest!: (value: Response) => void;
  const oldRequest = new Promise<Response>((resolve) => { releaseOldRequest = resolve; });
  let loginCount = 0;
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url === "/api/auth/login") {
      loginCount += 1;
      return response({ ...principal, user_id: loginCount === 1 ? "user-1" : "user-2", csrf_token: `csrf-${loginCount}` });
    }
    if (url === "/api/runs/run-1") return oldRequest;
    throw new Error(`Unexpected request: ${url}`);
  }));

  await login(principal.email, "first-password");
  const pending = getRun("run-1");
  await login(principal.email, "second-password");
  releaseOldRequest(response({}, 401));
  await expect(pending).rejects.toMatchObject({ status: 401 });
  expect(authPrincipal.value?.user_id).toBe("user-2");
  expect(authPrincipal.value?.csrf_token).toBe("csrf-2");
});

test("downloads Excel through the authenticated request and keeps the server filename", async () => {
  const blob = new Blob(["xlsx bytes"]);
  const createObjectURL = vi.fn(() => "blob:forgeagent-report");
  const revokeObjectURL = vi.fn();
  vi.stubGlobal("URL", { createObjectURL, revokeObjectURL });
  const clicked: { href: string | null; filename: string }[] = [];
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
    clicked.push({ href: this.getAttribute("href"), filename: this.download });
  });
  const fetchMock = vi.fn(async (url: string) => {
    if (url === "/api/auth/login") return response(principal);
    if (url === "/api/runs/run-1/report.xlsx") return {
      ok: true, status: 200,
      headers: new Headers({
        "Content-Type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "Content-Disposition": 'attachment; filename="forgeagent-analysis-2026-12-01-A-run-1.xlsx"',
      }),
      blob: async () => blob,
    } as Response;
    throw new Error(`Unexpected request: ${url}`);
  });
  vi.stubGlobal("fetch", fetchMock);
  await login(principal.email, "local-password");
  await downloadRunReport("run-1");

  expect(fetchMock).toHaveBeenCalledWith("/api/runs/run-1/report.xlsx", expect.objectContaining({
    credentials: "same-origin", cache: "no-store",
  }));
  expect(createObjectURL).toHaveBeenCalledWith(blob);
  expect(clicked).toEqual([{ href: "blob:forgeagent-report", filename: "forgeagent-analysis-2026-12-01-A-run-1.xlsx" }]);
  expect(document.querySelector('a[href="blob:forgeagent-report"]')).toBeNull();
  await new Promise((resolve) => setTimeout(resolve, 0));
  expect(revokeObjectURL).toHaveBeenCalledWith("blob:forgeagent-report");
});
