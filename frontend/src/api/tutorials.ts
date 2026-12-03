import { authenticatedFetch, mutationHeaders } from "./auth";
import { KnowledgeApiError } from "./knowledge";

export type TutorialRisk = "low" | "medium" | "high" | "critical";

export interface TutorialStepInput {
  title: string;
  chunk_ordinal: number;
  risk_level: TutorialRisk;
  required_ppe: string[];
  requires_shutdown: boolean;
  requires_loto: boolean;
  confirmation_prompt: string | null;
}

export interface TutorialSummary {
  id: string;
  title: string;
  trigger_question: string;
  status: "draft" | "published" | "retired";
  document_id: string;
  document_version_id: string;
  asset_code: string | null;
  asset_name: string | null;
  manufacturer: string | null;
  equipment_model: string | null;
  equipment_type: string | null;
  line_code: string | null;
  document_title: string | null;
  business_version: string | null;
  effective_from: string | null;
  effective_to: string | null;
  version_number: number | null;
  original_filename: string | null;
  step_count: number;
  has_high_risk: boolean;
  created_at: string;
  published_at: string | null;
}

export interface TutorialStepView {
  tutorial_title: string;
  asset_code: string;
  manufacturer: string;
  equipment_model: string;
  ordinal: number;
  total_steps: number;
  title: string;
  instruction: string;
  risk_level: TutorialRisk;
  required_ppe: string[];
  requires_shutdown: boolean;
  requires_loto: boolean;
  confirmation_prompt: string | null;
  document_title: string;
  version_number: number;
  original_filename: string;
  chunk_ordinal: number;
  source_content_sha256: string;
}

export interface TutorialCommandResult {
  interaction_id: string | null;
  tutorial_id: string;
  status: "active" | "completed" | "invalidated";
  action: "start" | "next" | "repeat" | "why" | "back" | "confirm";
  blocked: boolean;
  confirmation_token: string | null;
  step: TutorialStepView | null;
  answer: string;
}

async function checked<T>(response: Response): Promise<T> {
  if (!response.ok) throw new KnowledgeApiError(response.status);
  return await response.json() as T;
}

export async function listTutorials(signal?: AbortSignal): Promise<TutorialSummary[]> {
  return checked(await authenticatedFetch("/api/knowledge/tutorials", { signal }));
}

export async function createTutorial(input: {
  document_id: string;
  document_version_id: string;
  title: string;
  trigger_question: string;
  steps: TutorialStepInput[];
}): Promise<TutorialSummary> {
  return checked(await authenticatedFetch("/api/knowledge/tutorials", {
    method: "POST",
    headers: { "Content-Type": "application/json", ...mutationHeaders() },
    body: JSON.stringify(input),
  }));
}

export async function retireTutorial(tutorialId: string): Promise<void> {
  await checked(await authenticatedFetch(
    `/api/knowledge/tutorials/${encodeURIComponent(tutorialId)}/retire`,
    { method: "POST", headers: mutationHeaders() },
  ));
}

export async function commandTutorial(
  interactionId: string,
  command: string,
): Promise<TutorialCommandResult> {
  return checked(await authenticatedFetch("/api/knowledge/tutorials/command", {
    method: "POST",
    headers: { "Content-Type": "application/json", ...mutationHeaders() },
    body: JSON.stringify({ interaction_id: interactionId, command }),
  }));
}
