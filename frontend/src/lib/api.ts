export type HealthStatus = "healthy" | "unhealthy";

export interface DependencyHealth {
  status: HealthStatus;
  latency_ms: number;
  detail?: string;
}

export interface HealthReadyResponse {
  status: "ready" | "degraded";
  dependencies: {
    postgres: DependencyHealth;
    redis: DependencyHealth;
    minio: DependencyHealth;
  };
}

export interface PingJobResponse {
  job_id: string;
  correlation_id: string;
  status: "queued";
}

export interface DevUser {
  id: string;
  email: string;
  display_name: string;
}

export interface Workspace {
  id: string;
  name: string;
  slug: string;
  status: string;
  role?: string | null;
  created_at: string;
  updated_at: string;
}

export interface Agent {
  id: string;
  workspace_id: string;
  display_name: string;
  persona_summary: string;
  status: string;
  created_by: string;
  created_at: string;
  updated_at: string;
}

export type ConsentType =
  | "visual_likeness"
  | "voice_cloning"
  | "memory_ingestion"
  | "simulation_disclosure";

export interface ConsentRecord {
  id: string;
  workspace_id: string;
  agent_id: string;
  consent_type: ConsentType;
  status: "granted" | "revoked";
  scope: Record<string, unknown> | string;
  granted_at: string;
  revoked_at?: string | null;
  revocation_reason?: string | null;
}

export interface ConsentSummaryItem {
  consent_type: ConsentType;
  active: boolean;
  status: string | null;
  granted_at: string | null;
  revoked_at: string | null;
  scope: Record<string, unknown> | string;
}

export interface AuditLogItem {
  id: string;
  workspace_id: string;
  actor_user_id: string | null;
  action: string;
  resource_type: string;
  resource_id: string;
  correlation_id: string;
  metadata: Record<string, unknown> | string;
  created_at: string;
}

export interface DeletionAccepted {
  deletion_job_id: string;
  stream_job_id: string;
  deletion_scope: string;
  status: string;
}

export interface DeletionJob {
  id: string;
  workspace_id: string;
  agent_id: string | null;
  deletion_scope: string;
  target_resource_id: string;
  status: "queued" | "running" | "completed" | "failed";
  summary: Record<string, unknown> | string;
  error_message: string | null;
  correlation_id: string;
  created_at: string;
  completed_at: string | null;
}

export type AssetType = "photo" | "video" | "audio";
export type UploadPurpose = "memory" | "avatar" | "voice";

export interface PresignedUploadResponse {
  asset_id: string;
  storage_key: string;
  upload_url: string;
  expires_in: number;
}

export interface MediaJob {
  id: string;
  workspace_id: string;
  agent_id: string;
  media_asset_id: string;
  job_type: string;
  status: "queued" | "running" | "completed" | "failed";
  extracted_audio_key: string | null;
  frame_count: number;
  segment_count: number;
  duration_ms: number | null;
  error_message: string | null;
  correlation_id: string;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
}

export interface CompleteUploadResponse {
  asset_id: string;
  status: string;
  media_job: MediaJob | null;
}

export interface MediaFrame {
  id: string;
  frame_index: number;
  timestamp_ms: number;
  storage_key: string;
  width: number;
  height: number;
  sharpness_score: number | null;
  download_url: string | null;
}

export interface TranscriptSegment {
  id: string;
  media_asset_id: string;
  start_ms: number;
  end_ms: number;
  speaker_label: string;
  language: string;
  text: string;
  confidence: number | null;
  words: Array<Record<string, unknown>> | string;
}

export interface QualityGateResult {
  passed: boolean;
  face_count: number;
  min_resolution_ok: boolean;
  lighting_score: number;
  sharpness_score: number;
  head_pose?: { yaw: number; pitch: number; roll: number } | null;
  rejection_reasons: string[];
  warnings?: string[];
}

export interface MediaProvenance {
  media_asset: {
    id: string;
    asset_type: AssetType;
    storage_key: string;
    mime_type: string;
    byte_size: number;
    status: string;
    quality_metadata: { quality_gate?: QualityGateResult } | string;
    created_at: string;
  };
  frames: MediaFrame[];
  transcript_segments: TranscriptSegment[];
}

export class ApiError extends Error {
  public readonly status: number;
  public readonly detail: unknown;

  constructor(status: number, message: string, detail?: unknown) {
    super(message);
    this.status = status;
    this.detail = detail;
  }
}

const API_BASE = "/api";

export function getAuthHeaders(userId: string, workspaceId?: string): Record<string, string> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    "X-User-Id": userId,
  };
  if (workspaceId) {
    headers["X-Workspace-Id"] = workspaceId;
  }
  return headers;
}

async function parseError(response: Response): Promise<never> {
  let payload: unknown = null;
  try {
    payload = await response.json();
  } catch {
    throw new ApiError(response.status, `HTTP ${response.status} ${response.statusText}`);
  }

  const rawDetail = (payload as { detail?: unknown })?.detail;
  let message = `HTTP ${response.status}`;
  if (typeof rawDetail === "string") {
    message = rawDetail;
  } else if (rawDetail && typeof rawDetail === "object") {
    const obj = rawDetail as { detail?: string; consent_type?: string };
    if (obj.detail && obj.consent_type) {
      message = `${obj.detail} (${obj.consent_type})`;
    } else if (obj.detail) {
      message = obj.detail;
    } else {
      message = JSON.stringify(rawDetail);
    }
  } else if (Array.isArray(rawDetail)) {
    message = rawDetail.map((e) => (e as { msg?: string }).msg || JSON.stringify(e)).join("; ");
  }

  throw new ApiError(response.status, message, rawDetail);
}

async function apiJson<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE}${path}`, init);
  if (!response.ok) {
    await parseError(response);
  }
  return (await response.json()) as T;
}

export async function fetchHealthReady(signal?: AbortSignal): Promise<HealthReadyResponse> {
  const response = await fetch(`${API_BASE}/health/ready`, { signal });
  if (!response.ok && response.status !== 503) {
    throw new Error(`Health check failed with status ${response.status}`);
  }
  return (await response.json()) as HealthReadyResponse;
}

export async function enqueuePingJob(message = "frontend-ping"): Promise<PingJobResponse> {
  return apiJson<PingJobResponse>("/v1/system/ping-job", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ message }),
  });
}

export async function upsertDevUser(
  email = "dev@personalaiworld.local",
  displayName = "Dev User"
): Promise<DevUser> {
  return apiJson<DevUser>("/v1/identity/dev-user", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, display_name: displayName }),
  });
}

export async function createWorkspace(
  userId: string,
  name: string,
  slug: string
): Promise<Workspace> {
  return apiJson<Workspace>("/v1/workspaces", {
    method: "POST",
    headers: getAuthHeaders(userId),
    body: JSON.stringify({ name, slug }),
  });
}

export async function listWorkspaces(userId: string): Promise<Workspace[]> {
  return apiJson<Workspace[]>("/v1/workspaces", {
    headers: getAuthHeaders(userId),
  });
}

export async function createAgent(
  userId: string,
  workspaceId: string,
  displayName: string,
  personaSummary = ""
): Promise<Agent> {
  return apiJson<Agent>(`/v1/workspaces/${workspaceId}/agents`, {
    method: "POST",
    headers: getAuthHeaders(userId),
    body: JSON.stringify({ display_name: displayName, persona_summary: personaSummary }),
  });
}

export async function listAgents(userId: string, workspaceId: string): Promise<Agent[]> {
  return apiJson<Agent[]>(`/v1/workspaces/${workspaceId}/agents`, {
    headers: getAuthHeaders(userId),
  });
}

export async function deleteAgent(
  userId: string,
  workspaceId: string,
  agentId: string
): Promise<DeletionAccepted> {
  return apiJson<DeletionAccepted>(`/v1/workspaces/${workspaceId}/agents/${agentId}`, {
    method: "DELETE",
    headers: getAuthHeaders(userId),
  });
}

export async function getDeletionJob(
  userId: string,
  workspaceId: string,
  jobId: string
): Promise<DeletionJob> {
  return apiJson<DeletionJob>(`/v1/workspaces/${workspaceId}/deletion-jobs/${jobId}`, {
    headers: getAuthHeaders(userId),
  });
}

export async function recordConsent(
  userId: string,
  workspaceId: string,
  agentId: string,
  payload: {
    consent_type: ConsentType;
    status: "granted" | "revoked";
    scope?: Record<string, unknown>;
    revocation_reason?: string;
  }
): Promise<ConsentRecord> {
  return apiJson<ConsentRecord>(`/v1/workspaces/${workspaceId}/agents/${agentId}/consents`, {
    method: "POST",
    headers: getAuthHeaders(userId),
    body: JSON.stringify(payload),
  });
}

export async function getConsentSummary(
  userId: string,
  workspaceId: string,
  agentId: string
): Promise<ConsentSummaryItem[]> {
  return apiJson<ConsentSummaryItem[]>(
    `/v1/workspaces/${workspaceId}/agents/${agentId}/consents/summary`,
    { headers: getAuthHeaders(userId) }
  );
}

export async function listAuditLogs(
  userId: string,
  workspaceId: string,
  limit = 50
): Promise<AuditLogItem[]> {
  return apiJson<AuditLogItem[]>(`/v1/workspaces/${workspaceId}/audit-logs?limit=${limit}`, {
    headers: getAuthHeaders(userId),
  });
}

export async function initUpload(
  userId: string,
  workspaceId: string,
  payload: {
    agent_id: string;
    asset_type: AssetType;
    purpose: UploadPurpose;
    filename: string;
    mime_type: string;
    byte_size: number;
  }
): Promise<PresignedUploadResponse> {
  return apiJson<PresignedUploadResponse>("/v1/uploads/init", {
    method: "POST",
    headers: getAuthHeaders(userId, workspaceId),
    body: JSON.stringify(payload),
  });
}

export function uploadToPresignedUrl(
  uploadUrl: string,
  file: File,
  onProgress?: (percent: number) => void
): Promise<void> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("PUT", uploadUrl, true);
    xhr.setRequestHeader("Content-Type", file.type || "application/octet-stream");
    xhr.upload.onprogress = (ev) => {
      if (ev.lengthComputable && onProgress) {
        onProgress(Math.round((ev.loaded / ev.total) * 100));
      }
    };
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        onProgress?.(100);
        resolve();
      } else {
        reject(new Error(`Storage upload failed (${xhr.status})`));
      }
    };
    xhr.onerror = () => reject(new Error("Network error uploading to storage"));
    xhr.send(file);
  });
}

export async function completeUpload(
  userId: string,
  workspaceId: string,
  payload: { agent_id: string; asset_id: string; trigger_ingest?: boolean }
): Promise<CompleteUploadResponse> {
  return apiJson<CompleteUploadResponse>("/v1/uploads/complete", {
    method: "POST",
    headers: getAuthHeaders(userId, workspaceId),
    body: JSON.stringify(payload),
  });
}

export async function listMediaJobs(
  userId: string,
  workspaceId: string,
  agentId?: string
): Promise<MediaJob[]> {
  const qs = agentId ? `?agent_id=${encodeURIComponent(agentId)}` : "";
  return apiJson<MediaJob[]>(`/v1/media/jobs${qs}`, {
    headers: getAuthHeaders(userId, workspaceId),
  });
}

export async function getMediaJob(
  userId: string,
  workspaceId: string,
  jobId: string
): Promise<MediaJob> {
  return apiJson<MediaJob>(`/v1/workspaces/${workspaceId}/media/jobs/${jobId}`, {
    headers: getAuthHeaders(userId),
  });
}

export async function getMediaProvenance(
  userId: string,
  workspaceId: string,
  agentId: string,
  assetId: string,
  includeUrls = true
): Promise<MediaProvenance> {
  return apiJson<MediaProvenance>(
    `/v1/workspaces/${workspaceId}/agents/${agentId}/media/${assetId}/provenance?include_urls=${includeUrls}`,
    { headers: getAuthHeaders(userId) }
  );
}

export async function deleteMediaAsset(
  userId: string,
  workspaceId: string,
  agentId: string,
  assetId: string
): Promise<DeletionAccepted> {
  return apiJson<DeletionAccepted>(
    `/v1/workspaces/${workspaceId}/agents/${agentId}/media/${assetId}`,
    {
      method: "DELETE",
      headers: getAuthHeaders(userId),
    }
  );
}

export type RelationshipType = "owner" | "family" | "friend" | "guest";
export type PermissionTier = "full" | "memory_limited" | "public_only";

export interface RelationshipItem {
  id: string;
  workspace_id: string;
  agent_id: string;
  user_id: string;
  relationship_type: RelationshipType;
  permission_tier: PermissionTier;
  created_at: string;
  updated_at: string;
}

export async function listRelationships(
  userId: string,
  workspaceId: string,
  agentId: string
): Promise<RelationshipItem[]> {
  return apiJson<RelationshipItem[]>(
    `/v1/workspaces/${workspaceId}/agents/${agentId}/relationships`,
    { headers: getAuthHeaders(userId) }
  );
}

export async function upsertRelationship(
  userId: string,
  workspaceId: string,
  agentId: string,
  payload: {
    user_id: string;
    relationship_type: RelationshipType;
    permission_tier: PermissionTier;
  }
): Promise<RelationshipItem> {
  return apiJson<RelationshipItem>(
    `/v1/workspaces/${workspaceId}/agents/${agentId}/relationships`,
    {
      method: "PUT",
      headers: getAuthHeaders(userId),
      body: JSON.stringify(payload),
    }
  );
}

export interface ConversationItem {
  id: string;
  workspace_id: string;
  agent_id: string;
  user_id: string;
  title: string;
  created_at: string;
  updated_at: string;
}

export async function createConversation(
  userId: string,
  workspaceId: string,
  agentId: string,
  title = "Studio Conversation"
): Promise<ConversationItem> {
  return apiJson<ConversationItem>("/v1/conversations", {
    method: "POST",
    headers: getAuthHeaders(userId, workspaceId),
    body: JSON.stringify({ agent_id: agentId, title }),
  });
}

export async function reportClientVoiceMetrics(
  userId: string,
  workspaceId: string,
  payload: {
    agent_id: string;
    turn_id: string;
    conversation_id?: string | null;
    language: string;
    client_ttfa_ms: number;
    chunk_interarrival_p95_ms: number;
    underrun_count: number;
  }
): Promise<void> {
  const res = await fetch(`${API_BASE}/v1/voice/metrics/client`, {
    method: "POST",
    headers: getAuthHeaders(userId, workspaceId),
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    throw new Error(`Metrics upload failed (${res.status})`);
  }
}

export interface AvatarBuildResponse {
  status: string;
  workspace_id: string;
  agent_id: string;
  consent_type: string;
  mode?: string;
  avatar_version_id?: string;
  job_id?: string;
}

export interface AvatarManifestResponse {
  status: "ready" | "not_built";
  workspace_id: string;
  agent_id: string;
  avatar_version_id?: string;
  format?: string;
  avatar_url: string | null;
}

export async function triggerAvatarBuild(
  userId: string,
  workspaceId: string,
  agentId: string,
  mediaAssetIds: string[],
  mode: "vrm_3d" | "liveportrait_2d" = "vrm_3d"
): Promise<AvatarBuildResponse> {
  return apiJson<AvatarBuildResponse>(
    `/v1/workspaces/${workspaceId}/agents/${agentId}/avatar/build`,
    {
      method: "POST",
      headers: getAuthHeaders(userId, workspaceId),
      body: JSON.stringify({ media_asset_ids: mediaAssetIds, mode }),
    }
  );
}

export async function getAvatarManifest(
  userId: string,
  workspaceId: string,
  agentId: string
): Promise<AvatarManifestResponse> {
  return apiJson<AvatarManifestResponse>(
    `/v1/workspaces/${workspaceId}/agents/${agentId}/avatar/manifest`,
    {
      method: "GET",
      headers: getAuthHeaders(userId, workspaceId),
    }
  );
}
