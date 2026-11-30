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

export interface PingJobRequest {
  message?: string;
}

export interface PingJobResponse {
  job_id: string;
  correlation_id: string;
  status: "queued";
}

export interface JobEnvelope<TPayload = Record<string, unknown>> {
  job_id: string;
  job_type: string;
  payload: TPayload;
  correlation_id: string;
  idempotency_key: string | null;
  enqueued_at: string;
}

export type AllowlistedAvatarAction =
  | { type: "expression"; value: string; intensity?: number }
  | { type: "look_at"; target: [number, number, number] }
  | { type: "animation"; name: string }
  | { type: "focus_object"; object_id: string };

export type WsEvent =
  | { event: "transcript.partial"; text: string; language?: string }
  | { event: "transcript.final"; text: string; language?: string }
  | { event: "agent.text_chunk"; text: string }
  | { event: "agent.audio_chunk"; format: "pcm" | "opus"; data_b64: string }
  | { event: "avatar.action"; action: AllowlistedAvatarAction }
  | { event: "turn.complete"; turn_id: string }
  | { event: "system.error"; code: string; message: string };
