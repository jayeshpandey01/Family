import { useEffect, useState } from "react";
import {
  getConsentSummary,
  recordConsent,
  type ConsentSummaryItem,
  type ConsentType,
} from "../lib/api";

interface ConsentPanelProps {
  userId: string;
  workspaceId: string;
  agentId: string;
}

const CONSENT_LABELS: Record<ConsentType, { title: string; desc: string }> = {
  visual_likeness: {
    title: "Visual Likeness",
    desc: "Avatar reconstruction & 3DGS manifest access",
  },
  voice_cloning: {
    title: "Voice Cloning",
    desc: "Voice profile & IndicF5/Chatterbox TTS synthesis",
  },
  memory_ingestion: {
    title: "Memory Ingestion",
    desc: "Media upload, ffmpeg/ASR extraction & RAG indexing",
  },
  simulation_disclosure: {
    title: "Simulation Disclosure",
    desc: "AI simulation disclosure acknowledgment",
  },
};

export function ConsentPanel({ userId, workspaceId, agentId }: ConsentPanelProps) {
  const [items, setItems] = useState<ConsentSummaryItem[]>([]);
  const [expiresAt, setExpiresAt] = useState("");
  const [reason, setReason] = useState("user_requested");
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const loadSummary = async () => {
    if (!userId || !workspaceId || !agentId) {
      setItems([]);
      return;
    }
    try {
      const data = await getConsentSummary(userId, workspaceId, agentId);
      setItems(data);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to fetch consents");
    }
  };

  useEffect(() => {
    void loadSummary();
  }, [userId, workspaceId, agentId]);

  const handleAction = async (consentType: ConsentType, status: "granted" | "revoked") => {
    if (!userId || !workspaceId || !agentId) return;
    setBusy(true);
    setNotice(null);
    try {
      const scope = expiresAt.trim() ? { expires_at: new Date(expiresAt).toISOString() } : {};
      await recordConsent(userId, workspaceId, agentId, {
        consent_type: consentType,
        status,
        scope: status === "granted" ? scope : {},
        revocation_reason: status === "revoked" ? reason : undefined,
      });
      await loadSummary();
      setNotice(
        status === "revoked"
          ? `Revoked ${consentType} and queued cascade purge.`
          : `Granted ${consentType}.`
      );
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Consent update failed");
    } finally {
      setBusy(false);
    }
  };

  if (!agentId) {
    return <p className="studio-empty">Select or create an agent in the Workspace tab first.</p>;
  }

  return (
    <div className="studio-section">
      {error && <div className="studio-alert err">{error}</div>}
      {notice && <div className="studio-alert ok">{notice}</div>}

      <div className="studio-card">
        <div className="studio-row">
          <label className="studio-field">
            Optional Expiry
            <input
              type="datetime-local"
              value={expiresAt}
              onChange={(e) => setExpiresAt(e.target.value)}
            />
          </label>
          <label className="studio-field">
            Revocation Reason
            <input
              type="text"
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              placeholder="user_requested"
            />
          </label>
        </div>
      </div>

      {items.map((item) => {
        const meta = CONSENT_LABELS[item.consent_type];
        return (
          <div key={item.consent_type} className="studio-card">
            <div className="studio-card-head">
              <div>
                <strong>{meta.title}</strong>
                <p className="studio-meta">{meta.desc}</p>
              </div>
              <span className={`badge ${item.active ? "ok" : "warn"}`}>
                {item.active ? "granted" : item.status ?? "unset"}
              </span>
            </div>
            <div className="studio-row">
              <button
                type="button"
                onClick={() => void handleAction(item.consent_type, "granted")}
                disabled={busy}
              >
                Grant
              </button>
              <button
                type="button"
                className="danger"
                onClick={() => void handleAction(item.consent_type, "revoked")}
                disabled={busy}
              >
                Revoke & Purge
              </button>
            </div>
          </div>
        );
      })}
    </div>
  );
}
