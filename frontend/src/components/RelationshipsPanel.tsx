import { useEffect, useState } from "react";
import {
  listRelationships,
  upsertRelationship,
  type PermissionTier,
  type RelationshipItem,
  type RelationshipType,
} from "../lib/api";

interface RelationshipsPanelProps {
  userId: string;
  workspaceId: string;
  agentId: string;
}

export function RelationshipsPanel({ userId, workspaceId, agentId }: RelationshipsPanelProps) {
  const [items, setItems] = useState<RelationshipItem[]>([]);
  const [targetUserId, setTargetUserId] = useState(userId);
  const [relType, setRelType] = useState<RelationshipType>("family");
  const [tier, setTier] = useState<PermissionTier>("full");
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");

  const ready = Boolean(userId && workspaceId && agentId);

  const refresh = async () => {
    if (!ready) return;
    setError("");
    try {
      const rows = await listRelationships(userId, workspaceId, agentId);
      setItems(rows);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load relationships");
    }
  };

  useEffect(() => {
    setTargetUserId((prev) => prev || userId);
    void refresh();
  }, [userId, workspaceId, agentId]);

  const handleSave = async () => {
    if (!ready || !targetUserId.trim()) return;
    setError("");
    setStatus("Saving...");
    try {
      await upsertRelationship(userId, workspaceId, agentId, {
        user_id: targetUserId.trim(),
        relationship_type: relType,
        permission_tier: tier,
      });
      setStatus("Saved relationship policy.");
      await refresh();
    } catch (err) {
      setStatus("");
      setError(err instanceof Error ? err.message : "Failed to save relationship");
    }
  };

  if (!ready) {
    return <p className="muted">Select User, Workspace, and Agent first.</p>;
  }

  return (
    <div className="panel-stack">
      <div className="panel-row">
        <label>
          Target User ID
          <input
            value={targetUserId}
            onChange={(e) => setTargetUserId(e.target.value)}
            placeholder="UUID"
          />
        </label>
      </div>
      <div className="panel-row">
        <label>
          Relationship
          <select value={relType} onChange={(e) => setRelType(e.target.value as RelationshipType)}>
            <option value="owner">owner</option>
            <option value="family">family</option>
            <option value="friend">friend</option>
            <option value="guest">guest</option>
          </select>
        </label>
        <label>
          Permission Tier
          <select value={tier} onChange={(e) => setTier(e.target.value as PermissionTier)}>
            <option value="full">full</option>
            <option value="memory_limited">memory_limited</option>
            <option value="public_only">public_only</option>
          </select>
        </label>
      </div>
      <div className="panel-row">
        <button type="button" onClick={handleSave}>
          Save Relationship
        </button>
        <button type="button" onClick={refresh}>
          Refresh
        </button>
      </div>
      {status && <p className="status-ok">{status}</p>}
      {error && <p className="status-err">{error}</p>}

      <ul className="item-list">
        {items.map((item) => (
          <li key={item.id}>
            <code>{item.user_id.slice(0, 8)}</code> — <strong>{item.relationship_type}</strong> (
            {item.permission_tier})
          </li>
        ))}
      </ul>
    </div>
  );
}
