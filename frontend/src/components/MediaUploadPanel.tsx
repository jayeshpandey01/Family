import { useEffect, useState } from "react";
import {
  completeUpload,
  getAvatarManifest,
  getMediaJob,
  getMediaProvenance,
  initUpload,
  listMediaJobs,
  triggerAvatarBuild,
  uploadToPresignedUrl,
  type AssetType,
  type MediaJob,
  type MediaProvenance,
  type UploadPurpose,
} from "../lib/api";

interface MediaUploadPanelProps {
  userId: string;
  workspaceId: string;
  agentId: string;
  onAssetCompleted?: (assetId: string) => void;
  onAvatarReady?: (avatarUrl: string) => void;
}

type UploadStage = "idle" | "consent_init" | "uploading_s3" | "verifying_magic" | "processing" | "done";

function inferAssetType(mime: string): AssetType {
  if (mime.startsWith("video/")) return "video";
  if (mime.startsWith("audio/")) return "audio";
  return "photo";
}

export function MediaUploadPanel({
  userId,
  workspaceId,
  agentId,
  onAssetCompleted,
  onAvatarReady,
}: MediaUploadPanelProps) {
  const [file, setFile] = useState<File | null>(null);
  const [purpose, setPurpose] = useState<UploadPurpose>("memory");
  const [stage, setStage] = useState<UploadStage>("idle");
  const [progress, setProgress] = useState(0);
  const [jobs, setJobs] = useState<MediaJob[]>([]);
  const [latestProvenance, setLatestProvenance] = useState<MediaProvenance | null>(null);
  const [buildingAvatar, setBuildingAvatar] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadJobs = async () => {
    if (!userId || !workspaceId || !agentId) return;
    try {
      const list = await listMediaJobs(userId, workspaceId, agentId);
      setJobs(list);
    } catch {
      // Non-blocking refresh
    }
  };

  useEffect(() => {
    void loadJobs();
  }, [userId, workspaceId, agentId]);

  const handleUpload = async () => {
    if (!file || !userId || !workspaceId || !agentId) return;
    setError(null);
    setLatestProvenance(null);
    setProgress(0);

    try {
      setStage("consent_init");
      const assetType = inferAssetType(file.type || "image/png");
      const initRes = await initUpload(userId, workspaceId, {
        agent_id: agentId,
        asset_type: assetType,
        purpose,
        filename: file.name,
        mime_type: file.type || "application/octet-stream",
        byte_size: file.size,
      });

      setStage("uploading_s3");
      await uploadToPresignedUrl(initRes.upload_url, file, setProgress);

      setStage("verifying_magic");
      const compRes = await completeUpload(userId, workspaceId, {
        agent_id: agentId,
        asset_id: initRes.asset_id,
        trigger_ingest: true,
      });

      if (compRes.media_job) {
        setStage("processing");
        const jobId = compRes.media_job.id;
        for (let i = 0; i < 30; i++) {
          const job = await getMediaJob(userId, workspaceId, jobId);
          await loadJobs();
          if (job.status === "completed" || job.status === "failed") {
            const prov = await getMediaProvenance(userId, workspaceId, agentId, initRes.asset_id, false);
            setLatestProvenance(prov);
            onAssetCompleted?.(initRes.asset_id);
            break;
          }
          await new Promise((r) => setTimeout(r, 1000));
        }
      }
      setStage("done");
    } catch (err) {
      setStage("idle");
      setError(err instanceof Error ? err.message : "Upload failed");
    }
  };

  const handleBuildVrmAvatar = async () => {
    if (!latestProvenance || !userId || !workspaceId || !agentId) return;
    setError(null);
    setBuildingAvatar(true);
    try {
      const buildRes = await triggerAvatarBuild(
        userId,
        workspaceId,
        agentId,
        [latestProvenance.media_asset.id],
        "vrm_3d"
      );
      const targetVersion = buildRes.avatar_version_id;
      for (let i = 0; i < 30; i++) {
        const manifest = await getAvatarManifest(userId, workspaceId, agentId);
        if (
          manifest.status === "ready" &&
          manifest.avatar_url &&
          (!targetVersion || manifest.avatar_version_id === targetVersion)
        ) {
          onAvatarReady?.(manifest.avatar_url);
          break;
        }
        await new Promise((r) => setTimeout(r, 1000));
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Avatar build failed");
    } finally {
      setBuildingAvatar(false);
    }
  };

  if (!agentId) {
    return <p className="studio-empty">Select or create an agent in the Workspace tab first.</p>;
  }

  const qmeta =
    latestProvenance && typeof latestProvenance.media_asset.quality_metadata === "object"
      ? latestProvenance.media_asset.quality_metadata
      : null;
  const gate = qmeta?.quality_gate;

  return (
    <div className="studio-section">
      {error && <div className="studio-alert err">{error}</div>}

      <div className="studio-card">
        <h3>Upload Photo / Video / Audio</h3>
        <div className="studio-row">
          <label className="studio-field">
            Purpose
            <select
              value={purpose}
              onChange={(e) => setPurpose(e.target.value as UploadPurpose)}
            >
              <option value="memory">Memory Ingestion</option>
              <option value="avatar">Avatar Likeness</option>
              <option value="voice">Voice Cloning</option>
            </select>
          </label>
        </div>

        <input
          type="file"
          accept="image/jpeg,image/png,image/webp,video/mp4,video/quicktime,video/webm,audio/wav,audio/mpeg,audio/mp4,audio/ogg"
          onChange={(e) => setFile(e.target.files?.[0] ?? null)}
        />

        <button
          type="button"
          onClick={() => void handleUpload()}
          disabled={!file || (stage !== "idle" && stage !== "done")}
        >
          {stage === "idle" || stage === "done" ? "Upload & Run Quality Gate" : `Stage: ${stage}`}
        </button>

        {stage !== "idle" && (
          <div className="progress-wrap">
            <div className="progress-bar" style={{ width: `${progress}%` }} />
          </div>
        )}
      </div>

      {gate && (
        <div className="studio-card">
          <div className="studio-card-head">
            <strong>MediaPipe Quality Gate</strong>
            <span className={`badge ${gate.passed ? "ok" : "warn"}`}>
              {gate.passed ? "validated" : "rejected"}
            </span>
          </div>
          <p className="studio-meta">
            Faces: {gate.face_count} | Lighting: {gate.lighting_score} | Sharpness:{" "}
            {gate.sharpness_score}
          </p>
          {gate.head_pose && (
            <p className="studio-meta">
              Pose (deg): yaw {gate.head_pose.yaw}, pitch {gate.head_pose.pitch}, roll{" "}
              {gate.head_pose.roll}
            </p>
          )}
          {gate.rejection_reasons.length > 0 && (
            <p className="err-text">Reasons: {gate.rejection_reasons.join(", ")}</p>
          )}
          {purpose === "avatar" && gate.passed && (
            <button
              type="button"
              onClick={() => void handleBuildVrmAvatar()}
              disabled={buildingAvatar}
            >
              {buildingAvatar ? "Building 3D VRM Avatar..." : "Build 3D VRM Avatar"}
            </button>
          )}
        </div>
      )}

      <div className="studio-card">
        <div className="studio-card-head">
          <h3>Recent Media Jobs</h3>
          <button type="button" onClick={() => void loadJobs()}>
            Refresh
          </button>
        </div>
        {jobs.length === 0 ? (
          <p className="studio-meta">No media jobs yet.</p>
        ) : (
          <ul className="studio-list">
            {jobs.slice(0, 8).map((j) => (
              <li key={j.id} onClick={() => onAssetCompleted?.(j.media_asset_id)}>
                <span>
                  <code>{j.media_asset_id.slice(0, 8)}</code> ({j.frame_count}f / {j.segment_count}s)
                </span>
                <span className={`badge ${j.status === "completed" ? "ok" : "warn"}`}>
                  {j.status}
                </span>
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}
