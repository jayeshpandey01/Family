import { useEffect, useState } from "react";
import {
  createAgent,
  createWorkspace,
  deleteAgent,
  getDeletionJob,
  listAgents,
  listWorkspaces,
  upsertDevUser,
  type Agent,
  type DeletionJob,
  type Workspace,
} from "../lib/api";

interface WorkspacePanelProps {
  userId: string;
  workspaceId: string;
  agentId: string;
  onUserChange: (userId: string) => void;
  onWorkspaceChange: (workspaceId: string) => void;
  onAgentChange: (agentId: string) => void;
}

export function WorkspacePanel({
  userId,
  workspaceId,
  agentId,
  onUserChange,
  onWorkspaceChange,
  onAgentChange,
}: WorkspacePanelProps) {
  const [email, setEmail] = useState("dev@personalaiworld.local");
  const [displayName, setDisplayName] = useState("Dev User");
  const [workspaces, setWorkspaces] = useState<Workspace[]>([]);
  const [agents, setAgents] = useState<Agent[]>([]);
  const [wsName, setWsName] = useState("");
  const [wsSlug, setWsSlug] = useState("");
  const [agentName, setAgentName] = useState("");
  const [agentPersona, setAgentPersona] = useState("");
  const [deletionJob, setDeletionJob] = useState<DeletionJob | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const refreshWorkspaces = async (uid: string) => {
    if (!uid) return;
    try {
      const list = await listWorkspaces(uid);
      setWorkspaces(list);
      if (list.length > 0 && !list.some((w) => w.id === workspaceId)) {
        onWorkspaceChange(list[0].id);
      }
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load workspaces");
    }
  };

  const refreshAgents = async (uid: string, wsId: string) => {
    if (!uid || !wsId) {
      setAgents([]);
      return;
    }
    try {
      const list = await listAgents(uid, wsId);
      setAgents(list);
      if (list.length > 0 && !list.some((a) => a.id === agentId)) {
        onAgentChange(list[0].id);
      } else if (list.length === 0) {
        onAgentChange("");
      }
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load agents");
    }
  };

  useEffect(() => {
    void refreshWorkspaces(userId);
  }, [userId]);

  useEffect(() => {
    void refreshAgents(userId, workspaceId);
  }, [userId, workspaceId]);

  const handleBootstrapUser = async () => {
    setBusy(true);
    try {
      const u = await upsertDevUser(email, displayName);
      onUserChange(u.id);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create dev user");
    } finally {
      setBusy(false);
    }
  };

  const handleCreateWorkspace = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!userId || !wsName.trim() || !wsSlug.trim()) return;
    setBusy(true);
    try {
      const ws = await createWorkspace(userId, wsName.trim(), wsSlug.trim());
      setWsName("");
      setWsSlug("");
      await refreshWorkspaces(userId);
      onWorkspaceChange(ws.id);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create workspace");
    } finally {
      setBusy(false);
    }
  };

  const handleCreateAgent = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!userId || !workspaceId || !agentName.trim()) return;
    setBusy(true);
    try {
      const ag = await createAgent(userId, workspaceId, agentName.trim(), agentPersona.trim());
      setAgentName("");
      setAgentPersona("");
      await refreshAgents(userId, workspaceId);
      onAgentChange(ag.id);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create agent");
    } finally {
      setBusy(false);
    }
  };

  const handleDeleteAgent = async () => {
    if (!userId || !workspaceId || !agentId) return;
    if (!window.confirm("Hard-delete this agent and all S3/DB/Redis artifacts?")) return;
    setBusy(true);
    try {
      const accepted = await deleteAgent(userId, workspaceId, agentId);
      const poll = async () => {
        const job = await getDeletionJob(userId, workspaceId, accepted.deletion_job_id);
        setDeletionJob(job);
        if (job.status === "queued" || job.status === "running") {
          setTimeout(() => void poll(), 1000);
        } else {
          await refreshAgents(userId, workspaceId);
        }
      };
      void poll();
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to delete agent");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="studio-section">
      {error && <div className="studio-alert err">{error}</div>}

      <div className="studio-card">
        <h3>1. Dev Identity</h3>
        <div className="studio-row">
          <input
            type="email"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            placeholder="Email"
          />
          <input
            type="text"
            value={displayName}
            onChange={(e) => setDisplayName(e.target.value)}
            placeholder="Name"
          />
        </div>
        <button type="button" onClick={handleBootstrapUser} disabled={busy}>
          Create / Use Dev User
        </button>
        {userId && (
          <p className="studio-meta">
            User: <code>{userId}</code>
          </p>
        )}
      </div>

      <div className="studio-card">
        <h3>2. Workspace</h3>
        <select value={workspaceId} onChange={(e) => onWorkspaceChange(e.target.value)}>
          <option value="">-- Select Workspace --</option>
          {workspaces.map((w) => (
            <option key={w.id} value={w.id}>
              {w.name} ({w.slug})
            </option>
          ))}
        </select>
        <form onSubmit={handleCreateWorkspace} className="studio-form">
          <input
            type="text"
            value={wsName}
            onChange={(e) => setWsName(e.target.value)}
            placeholder="Workspace name"
          />
          <input
            type="text"
            value={wsSlug}
            onChange={(e) => setWsSlug(e.target.value.toLowerCase().replace(/[^a-z0-9-]/g, "-"))}
            placeholder="slug-name"
          />
          <button type="submit" disabled={busy || !userId}>
            Create Workspace
          </button>
        </form>
      </div>

      <div className="studio-card">
        <h3>3. Agent</h3>
        <select
          value={agentId}
          onChange={(e) => onAgentChange(e.target.value)}
          disabled={!workspaceId}
        >
          <option value="">-- Select Agent --</option>
          {agents.map((a) => (
            <option key={a.id} value={a.id}>
              {a.display_name}
            </option>
          ))}
        </select>
        <form onSubmit={handleCreateAgent} className="studio-form">
          <input
            type="text"
            value={agentName}
            onChange={(e) => setAgentName(e.target.value)}
            placeholder="Agent display name"
          />
          <input
            type="text"
            value={agentPersona}
            onChange={(e) => setAgentPersona(e.target.value)}
            placeholder="Persona summary (optional)"
          />
          <div className="studio-row">
            <button type="submit" disabled={busy || !workspaceId}>
              Create Agent
            </button>
            <button
              type="button"
              className="danger"
              onClick={handleDeleteAgent}
              disabled={busy || !agentId}
            >
              Cascade Delete
            </button>
          </div>
        </form>
        {deletionJob && (
          <p className="studio-meta">
            Deletion job <code>{deletionJob.id.slice(0, 8)}</code>: <strong>{deletionJob.status}</strong>
          </p>
        )}
      </div>
    </div>
  );
}
