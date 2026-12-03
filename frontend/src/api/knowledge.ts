import { authenticatedFetch, mutationHeaders } from "./auth";

export type KnowledgeStatus = "queued" | "parsing" | "completed" | "failed";
export type KnowledgeDocumentKind = "general" | "equipment";
export type EquipmentDocumentCategory = "manual" | "sop" | "inspection" | "troubleshooting" | "training" | "safety";
export type EquipmentValidity = "draft" | "future" | "effective" | "expired" | "retired";

export interface EquipmentAsset {
  id: string;
  line_id: string;
  line_code: string | null;
  line_name: string | null;
  asset_code: string;
  name: string;
  manufacturer: string;
  model: string;
  equipment_type: string;
  active: boolean;
  created_by: string;
  created_at: string;
  updated_at: string;
}

export interface ManufacturingLineOption {
  id: string;
  code: string;
  name: string;
  factory_id: string;
  factory_code: string;
}

export interface EquipmentDocumentProfile {
  asset_id: string;
  category: EquipmentDocumentCategory;
  language_code: string;
  business_version: string;
  effective_from: string;
  effective_to: string | null;
}

export interface CreateKnowledgeDocumentInput {
  title: string;
  document_kind: KnowledgeDocumentKind;
  equipment?: EquipmentDocumentProfile;
}

export interface CreateEquipmentAssetInput {
  line_id: string;
  asset_code: string;
  name: string;
  manufacturer: string;
  model: string;
  equipment_type: string;
}

interface KnowledgeDocumentBase {
  id: string;
  title: string;
  created_by: string;
  created_at: string;
  updated_at: string;
  document_kind: KnowledgeDocumentKind;
  equipment_asset_id: string | null;
  asset_code: string | null;
  line_id: string | null;
  line_code: string | null;
  manufacturer: string | null;
  equipment_model: string | null;
  equipment_type: string | null;
  document_category: EquipmentDocumentCategory | null;
  language_code: string | null;
  business_version: string | null;
  effective_from: string | null;
  effective_to: string | null;
  publication_status: "draft" | "approved" | "retired" | null;
  validity_status: EquipmentValidity | null;
  approved_by: string | null;
  approved_at: string | null;
}

export interface KnowledgeVersion {
  id: string;
  version_number: number;
  original_filename: string;
  extension: string;
  media_type: string;
  byte_size: number;
  sha256: string;
  status: KnowledgeStatus;
  parser: string | null;
  attempt_count: number;
  error_code: string | null;
  created_by: string;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface KnowledgeDocumentSummary extends KnowledgeDocumentBase {
  latest_version_id: string | null;
  version_number: number | null;
  original_filename: string | null;
  status: KnowledgeStatus | null;
  error_code: string | null;
  version_created_at: string | null;
}

export interface KnowledgeDocumentDetail extends KnowledgeDocumentBase {
  versions: KnowledgeVersion[];
}

export interface KnowledgeChunk {
  ordinal: number;
  content: string;
  char_start: number;
  char_end: number;
  content_sha256: string;
  locator: Record<string, unknown>;
}

export interface KnowledgeSearchHit {
  citation_id: string;
  document_id: string;
  document_title: string;
  version_id: string;
  version_number: number;
  original_filename: string;
  chunk_ordinal: number;
  content: string;
  char_start: number;
  char_end: number;
  content_sha256: string;
  score: number;
}

export class KnowledgeApiError extends Error {
  constructor(public readonly status: number) {
    super(`Knowledge API returned ${status}`);
  }
}

async function checked<T>(response: Response): Promise<T> {
  if (!response.ok) throw new KnowledgeApiError(response.status);
  return await response.json() as T;
}

export async function listKnowledgeDocuments(signal?: AbortSignal): Promise<KnowledgeDocumentSummary[]> {
  return checked(await authenticatedFetch("/api/knowledge/documents?limit=100", { signal }));
}

export async function getKnowledgeDocument(id: string, signal?: AbortSignal): Promise<KnowledgeDocumentDetail> {
  return checked(await authenticatedFetch(`/api/knowledge/documents/${encodeURIComponent(id)}`, { signal }));
}

export async function createKnowledgeDocument(input: CreateKnowledgeDocumentInput): Promise<KnowledgeDocumentDetail> {
  return checked(await authenticatedFetch("/api/knowledge/documents", {
    method: "POST",
    headers: { "Content-Type": "application/json", ...mutationHeaders() },
    body: JSON.stringify(input),
  }));
}

export async function listEquipmentAssets(signal?: AbortSignal): Promise<EquipmentAsset[]> {
  return checked(await authenticatedFetch("/api/knowledge/equipment-assets", { signal }));
}

export async function listManufacturingLines(signal?: AbortSignal): Promise<ManufacturingLineOption[]> {
  const catalog = await checked<{ lines: ManufacturingLineOption[] }>(
    await authenticatedFetch("/api/manufacturing/access/catalog", { signal }),
  );
  return catalog.lines;
}

export async function createEquipmentAsset(input: CreateEquipmentAssetInput): Promise<EquipmentAsset> {
  return checked(await authenticatedFetch("/api/knowledge/equipment-assets", {
    method: "POST",
    headers: { "Content-Type": "application/json", ...mutationHeaders() },
    body: JSON.stringify(input),
  }));
}

export async function publishEquipmentDocument(documentId: string): Promise<void> {
  await checked(await authenticatedFetch(
    `/api/knowledge/documents/${encodeURIComponent(documentId)}/publish`,
    { method: "POST", headers: mutationHeaders() },
  ));
}

export async function uploadKnowledgeVersion(documentId: string, file: File): Promise<KnowledgeVersion> {
  const query = new URLSearchParams({ filename: file.name });
  return checked(await authenticatedFetch(
    `/api/knowledge/documents/${encodeURIComponent(documentId)}/versions?${query.toString()}`,
    { method: "POST", headers: { "Content-Type": file.type || "application/octet-stream", ...mutationHeaders() }, body: file },
  ));
}

export async function retryKnowledgeVersion(documentId: string, versionId: string): Promise<void> {
  await checked(await authenticatedFetch(
    `/api/knowledge/documents/${encodeURIComponent(documentId)}/versions/${encodeURIComponent(versionId)}/retry`,
    { method: "POST", headers: mutationHeaders() },
  ));
}

export async function listKnowledgeChunks(documentId: string, versionId: string): Promise<KnowledgeChunk[]> {
  return checked(await authenticatedFetch(
    `/api/knowledge/documents/${encodeURIComponent(documentId)}/versions/${encodeURIComponent(versionId)}/chunks`,
  ));
}

export async function searchKnowledge(query: string, signal?: AbortSignal): Promise<KnowledgeSearchHit[]> {
  const search = new URLSearchParams({ q: query, limit: "5" });
  return checked(await authenticatedFetch(`/api/knowledge/search?${search.toString()}`, { signal }));
}
