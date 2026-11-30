import { useEffect, useState } from "react";
import {
  deleteMediaAsset,
  getMediaProvenance,
  listAuditLogs,
  listMediaJobs,
  type AuditLogItem,
  type MediaJob,
  type MediaProvenance,
} from "../lib/api";

interface ProvenancePanelProps {
  userId: string;
  workspaceId: string;
  agentId: string;
  selectedAssetId: string;
  onSelectAsset: (assetId: string) => void;
}

export function ProvenancePanel({
  userId,
  workspaceId,
  agentId,
  selectedAssetId,
  onSelectAsset,
}: ProvenancePanelProps) {
  const [jobs, setJobs] = useState<MediaJob[]>([]);
  const [provenance, setProvenance] = useState<MediaProvenance | null>(null);
  const [audits, setAudits] = useState<AuditLogItem[]>([]);
  const [error, setError] = useState<string | null>(null);

  const loadAll = async () => {
    if (!userId || !workspaceId) return;
    try {
      const [jobList, auditList] = await Promise.all([
        agentId ? listMediaJobs(userId, workspaceId, agentId) : Promise.resolve([]),
        listAuditLogs(userId, workspaceId, 25),
      ]);
      setJobs(jobList);
      setAudits(auditList);
      if (agentId && selectedAssetId) {
        const prov = await getMediaProvenance(userId, workspaceId, agentId, selectedAssetId, true);
        setProvenance(prov);
      } else {
        setProvenance(null);
      }
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load provenance");
    }
  };

  useEffect(() => {
    void loadAll();
  }, [userId, workspaceId, agentId, selectedAssetId]);

  const handleDeleteAsset = async () => {
    if (!selectedAssetId || !agentId) return;
    if (!window.confirm("Cascade hard-delete this media asset and all derived frames/transcripts?"))
      return;
    try {
      await deleteMediaAsset(userId, workspaceId, agentId, selectedAssetId);
      onSelectAsset("");
      setProvenance(null);
      await loadAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to delete asset");
    }
  };

  return (
    <div className="studio-section">
      {error && <div className="studio-alert err">{error}</div>}

      <div className="studio-card">
        <div className="studio-card-head">
          <h3>Asset Provenance</h3>
          <button type="button" onClick={() => void loadAll()}>
            Refresh
          </button>
        </div>
        <select value={selectedAssetId} onChange={(e) => onSelectAsset(e.target.value)}>
          <option value="">-- Select Media Asset --</option>
          {jobs.map((j) => (
            <option key={j.media_asset_id} value={j.media_asset_id}>
              {j.media_asset_id.slice(0, 8)} ({j.status})
            </option>
          ))}
        </select>

        {provenance && (
          <>
            <div className="studio-row">
              <span className="studio-meta">
                Status: <strong>{provenance.media_asset.status}</strong>
              </span>
              <button type="button" className="danger" onClick={() => void handleDeleteAsset()}>
                Delete Asset
              </button>
            </div>

            {provenance.frames.length > 0 && (
              <div>
                <h4>Keyframes ({provenance.frames.length})</h4>
                <div className="frame-grid">
                  {provenance.frames.map((f) => (
                    <figure key={f.id} className="frame-thumb">
                      {f.download_url && <img src={f.download_url} alt={`Frame ${f.frame_index}`} />}
                      <figcaption>{f.timestamp_ms}ms</figcaption>
                    </figure>
                  ))}
                </div>
              </div>
            )}

            <div>
              <h4>Transcripts ({provenance.transcript_segments.length})</h4>
              {provenance.transcript_segments.length === 0 ? (
                <p className="studio-meta">No transcript segments.</p>
              ) : (
                <ul className="studio-list">
                  {provenance.transcript_segments.map((s) => (
                    <li key={s.id} className="transcript-item">
                      <span className="studio-meta">
                        [{s.start_ms}–{s.end_ms}ms] {s.speaker_label} ({s.language})
                      </span>
                      <span>{s.text}</span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </>
        )}
      </div>

      <div className="studio-card">
        <h3>Audit Log ({audits.length})</h3>
        <ul className="studio-list">
          {audits.map((a) => (
            <li key={a.id} className="transcript-item">
              <strong>{a.action}</strong>
              <span className="studio-meta">
                {a.resource_type} | corr: <code>{a.correlation_id.slice(0, 8)}</code>
              </span>
            </li>
          ))}
        </ul>
      </div>
    </div>
  );
}
