import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, expect, test, vi } from "vitest";
import { authPrincipal, clearAuth } from "../api/auth";
import { putBudget } from "../api/governance";
import GovernanceView from "./GovernanceView.vue";

afterEach(() => { clearAuth(); vi.unstubAllGlobals(); });

test("shows authoritative usage and saves budget with CSRF", async () => {
  authPrincipal.value = { user_id: "admin-1", email: "a@example.test", tenant_id: "t-1", tenant_name: "T", role: "admin", csrf_token: "csrf-1", auth_method: "local" };
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    if (url === "/api/governance/budget" && init?.method === "PUT") return { ok: true, json: async () => ({ monthly_token_limit: 200, monthly_cost_microusd_limit: null, used_tokens: 15, used_cost_microusd: 0, calls: 1 }) } as Response;
    if (url === "/api/governance/budget") return { ok: true, json: async () => ({ monthly_token_limit: 100, monthly_cost_microusd_limit: null, used_tokens: 15, used_cost_microusd: 0, calls: 1 }) } as Response;
    if (url === "/api/governance/retention") return { ok: true, json: async () => ({ audit_min_days: 365, report_retention_days: 365, legal_hold: false }) } as Response;
    if (url === "/api/governance/audit") return { ok: true, json: async () => ({ items: [], next_before_id: null, chain_valid: true }) } as Response;
    throw new Error(String(url));
  });
  vi.stubGlobal("fetch", fetchMock);
  const wrapper = mount(GovernanceView); await flushPromises();
  expect(wrapper.text()).toContain("15 tokens"); expect(wrapper.text()).toContain("未配置价格"); expect(wrapper.text()).toContain("链校验通过");
  await putBudget({ monthly_token_limit: 200, monthly_cost_microusd_limit: null });
  const request = fetchMock.mock.calls.find(([, init]) => init?.method === "PUT");
  expect(request?.[1]?.headers).toMatchObject({ "X-CSRF-Token": "csrf-1" });
  wrapper.unmount();
});
