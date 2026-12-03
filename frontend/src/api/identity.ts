import { authenticatedFetch, mutationHeaders, type Role } from "./auth";

export interface ManagedUser {
  id: string;
  email: string;
  role: Role;
  active: boolean;
  auth_source: "local" | "oidc";
  last_identity_sync_at: string | null;
  created_at: string;
}

async function checked<T>(response: Response): Promise<T> {
  if (!response.ok) throw new Error(`Identity API returned ${response.status}`);
  return await response.json() as T;
}

export async function listManagedUsers(signal?: AbortSignal): Promise<ManagedUser[]> {
  return checked(await authenticatedFetch("/api/identity/users", { signal }));
}

export async function updateManagedUser(
  userId: string, role: Role, active: boolean,
): Promise<ManagedUser> {
  return checked(await authenticatedFetch(`/api/identity/users/${encodeURIComponent(userId)}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json", ...mutationHeaders() },
    body: JSON.stringify({ role, active }),
  }));
}
