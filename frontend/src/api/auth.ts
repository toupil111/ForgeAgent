import { shallowRef } from "vue";

export type Role = "viewer" | "operator" | "approver" | "admin";

export interface AuthPrincipal {
  user_id: string;
  email: string;
  tenant_id: string;
  tenant_name: string;
  role: Role;
  csrf_token: string;
  auth_method: "local" | "oidc";
}

export interface AuthCapabilities {
  mode: "local" | "hybrid" | "oidc";
  local_login: boolean;
  oidc_login: boolean;
}

export class AuthApiError extends Error {
  constructor(public readonly status: number) {
    super(`Authentication API returned ${status}`);
  }
}

/** 只在内存保存 CSRF Token；Cookie 由浏览器管理且不可被 JavaScript 读取。 */
export const authPrincipal = shallowRef<AuthPrincipal | null>(null);
let authVersion = 0;
const selectedSessionKey = "forgeagent.selectedSessionId";
const accountScopeKey = "forgeagent.accountScope";

function forgetSelectedSession(): void {
  try {
    localStorage.removeItem(selectedSessionKey);
    localStorage.removeItem(accountScopeKey);
  } catch { /* 浏览器禁用存储时不影响登录和服务端隔离。 */ }
}

export function clearAuth(): void {
  authVersion += 1;
  authPrincipal.value = null;
  forgetSelectedSession();
}

function rememberPrincipal(principal: AuthPrincipal): void {
  const scope = `${principal.tenant_id}:${principal.user_id}`;
  try {
    const prior = localStorage.getItem(accountScopeKey);
    if (prior !== scope) localStorage.removeItem(selectedSessionKey);
    localStorage.setItem(accountScopeKey, scope);
  } catch { /* 当前选择仅用于界面；存储失败不影响服务端身份。 */ }
  authVersion += 1;
  authPrincipal.value = principal;
}

export function mutationHeaders(): Record<string, string> {
  return authPrincipal.value ? { "X-CSRF-Token": authPrincipal.value.csrf_token } : {};
}

/** 旧登录态的迟到 401 不能清掉刚建立的新登录态。 */
export async function authenticatedFetch(input: string, init?: RequestInit): Promise<Response> {
  const version = authVersion;
  const response = await fetch(input, { credentials: "same-origin", ...init });
  if (response.status === 401 && version === authVersion) clearAuth();
  return response;
}

export async function restoreAuth(): Promise<AuthPrincipal | null> {
  const version = authVersion;
  const response = await fetch("/api/auth/me", { credentials: "same-origin", cache: "no-store" });
  if (version !== authVersion) return authPrincipal.value;
  if (response.status === 401) {
    clearAuth();
    return null;
  }
  if (!response.ok) throw new AuthApiError(response.status);
  const principal = (await response.json()) as AuthPrincipal;
  if (version === authVersion) rememberPrincipal(principal);
  return authPrincipal.value;
}

export async function getAuthCapabilities(): Promise<AuthCapabilities> {
  const response = await fetch("/api/auth/capabilities", { cache: "no-store" });
  if (!response.ok) throw new AuthApiError(response.status);
  return await response.json() as AuthCapabilities;
}

export async function login(email: string, password: string): Promise<AuthPrincipal> {
  const response = await fetch("/api/auth/login", {
    method: "POST",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, password }),
  });
  if (!response.ok) throw new AuthApiError(response.status);
  const principal = (await response.json()) as AuthPrincipal;
  rememberPrincipal(principal);
  return principal;
}

export async function logout(): Promise<void> {
  const response = await authenticatedFetch("/api/auth/logout", {
    method: "POST",
    headers: mutationHeaders(),
  });
  if (!response.ok && response.status !== 401) throw new AuthApiError(response.status);
  clearAuth();
}
