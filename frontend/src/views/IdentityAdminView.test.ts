import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, expect, test, vi } from "vitest";
import IdentityAdminView from "./IdentityAdminView.vue";
import { authPrincipal, clearAuth } from "../api/auth";

const user = {
  id: "user-2",
  email: "operator@example.test",
  role: "viewer",
  active: true,
  auth_source: "oidc",
  last_identity_sync_at: null,
  created_at: "2026-12-03T00:00:00Z",
};

function response(body: unknown, status = 200): Response {
  return { ok: status >= 200 && status < 300, status, json: async () => body } as Response;
}

afterEach(() => {
  clearAuth();
  vi.unstubAllGlobals();
});

test("lists tenant accounts and sends role and lifecycle updates with CSRF", async () => {
  authPrincipal.value = {
    user_id: "admin-1", email: "admin@example.test", tenant_id: "tenant-1",
    tenant_name: "Tenant 1", role: "admin", csrf_token: "csrf-1", auth_method: "local",
  };
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    if (url === "/api/identity/users" && !init?.method) return response([user]);
    if (url === "/api/identity/users/user-2" && init?.method === "PATCH") {
      const body = JSON.parse(init.body as string) as { role: string; active: boolean };
      return response({ ...user, ...body });
    }
    throw new Error(`Unexpected request: ${url}`);
  });
  vi.stubGlobal("fetch", fetchMock);

  const wrapper = mount(IdentityAdminView);
  await flushPromises();
  expect(wrapper.text()).toContain("operator@example.test");
  expect(wrapper.text()).toContain("OIDC / ACTIVE");

  await wrapper.get("select").setValue("operator");
  await flushPromises();
  const roleUpdate = fetchMock.mock.calls.find(([, init]) =>
    init?.method === "PATCH" && JSON.parse(init.body as string).role === "operator",
  );
  expect(roleUpdate?.[1]?.headers).toMatchObject({ "X-CSRF-Token": "csrf-1" });
  expect(wrapper.get("select").element).toHaveProperty("value", "operator");

  await wrapper.get("button").trigger("click");
  await flushPromises();
  const lastBody = JSON.parse(fetchMock.mock.calls.at(-1)?.[1]?.body as string);
  expect(lastBody).toEqual({ role: "operator", active: false });
  expect(wrapper.text()).toContain("OIDC / DISABLED");
  wrapper.unmount();
});

test("shows the protected-admin error when the server rejects an update", async () => {
  authPrincipal.value = {
    user_id: "admin-1", email: "admin@example.test", tenant_id: "tenant-1",
    tenant_name: "Tenant 1", role: "admin", csrf_token: "csrf-1", auth_method: "local",
  };
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (url === "/api/identity/users" && !init?.method) return response([{ ...user, role: "admin" }]);
    if (url === "/api/identity/users/user-2") return response({ detail: "active admin required" }, 409);
    throw new Error(`Unexpected request: ${url}`);
  }));

  const wrapper = mount(IdentityAdminView);
  await flushPromises();
  await wrapper.get("button").trigger("click");
  await flushPromises();
  expect(wrapper.get("[role='alert']").text()).toContain("至少一名活跃管理员");
  wrapper.unmount();
});
