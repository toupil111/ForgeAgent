import { RunApiError, type RunModelBinding, type RunModelChoice, type RunStatus } from "./runs";
import { authenticatedFetch, mutationHeaders } from "./auth";

export interface SessionSummary {
  id: string;
  title: string;
  created_at: string;
  updated_at: string;
}

export interface SessionRunSummary extends RunModelBinding {
  id: string;
  turn_index: number;
  prompt: string;
  status: RunStatus;
  result: string | null;
  approval_status: string | null;
  created_at: string;
  updated_at: string;
}

export interface SessionPage {
  items: SessionSummary[];
  next_cursor: string | null;
}

export interface SessionRunPage {
  items: SessionRunSummary[];
  next_before_turn: number | null;
}

export interface CreatedSessionRun {
  id: string;
  session_id: string;
  turn_index: number;
  status: RunStatus;
}

async function readJson<T>(response: Response): Promise<T> {
  if (!response.ok) throw new RunApiError(response.status);
  return (await response.json()) as T;
}

export async function listSessions(cursor?: string): Promise<SessionPage> {
  const query = cursor ? `?${new URLSearchParams({ cursor })}` : "";
  return readJson<SessionPage>(await authenticatedFetch(`/api/sessions${query}`));
}

export async function getSession(sessionId: string): Promise<SessionSummary> {
  return readJson<SessionSummary>(await authenticatedFetch(`/api/sessions/${encodeURIComponent(sessionId)}`));
}

export async function createSession(title = "新会话"): Promise<SessionSummary> {
  return readJson<SessionSummary>(await authenticatedFetch("/api/sessions", {
    method: "POST",
    headers: { "Content-Type": "application/json", ...mutationHeaders() },
    body: JSON.stringify({ title }),
  }));
}

export async function listSessionRuns(sessionId: string, beforeTurn?: number): Promise<SessionRunPage> {
  const query = beforeTurn ? `?${new URLSearchParams({ before_turn: String(beforeTurn) })}` : "";
  return readJson<SessionRunPage>(await authenticatedFetch(`/api/sessions/${encodeURIComponent(sessionId)}/runs${query}`));
}

/** 调用方保留 clientTurnId；网络重试复用同一个键，避免多创建一轮。 */
export async function createSessionRun(
  sessionId: string,
  prompt: string,
  clientTurnId: string,
  model: RunModelChoice = "demo",
  signal?: AbortSignal,
): Promise<CreatedSessionRun> {
  return readJson<CreatedSessionRun>(await authenticatedFetch(`/api/sessions/${encodeURIComponent(sessionId)}/runs`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...mutationHeaders() },
    body: JSON.stringify({ prompt, client_turn_id: clientTurnId, model }),
    signal,
  }));
}
