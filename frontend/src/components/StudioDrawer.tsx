import { useState } from "react";
import { ConsentPanel } from "./ConsentPanel";
import { ConversationPanel } from "./ConversationPanel";
import { MediaUploadPanel } from "./MediaUploadPanel";
import { ProvenancePanel } from "./ProvenancePanel";
import { RelationshipsPanel } from "./RelationshipsPanel";
import { WorkspacePanel } from "./WorkspacePanel";
import type { Portrait2DPlayer } from "../lib/portraitPlayer";

type StudioTab = "workspace" | "consent" | "relationships" | "media" | "provenance" | "chat";

interface StudioDrawerProps {
  userId: string;
  workspaceId: string;
  agentId: string;
  onUserChange: (id: string) => void;
  onWorkspaceChange: (id: string) => void;
  onAgentChange: (id: string) => void;
  onAvatarReady?: (avatarUrl: string) => void;
  portraitPlayer?: Portrait2DPlayer;
  fallback2d?: boolean;
}

export function StudioDrawer({
  userId,
  workspaceId,
  agentId,
  onUserChange,
  onWorkspaceChange,
  onAgentChange,
  onAvatarReady,
  portraitPlayer,
  fallback2d = false,
}: StudioDrawerProps) {
  const [open, setOpen] = useState(true);
  const [tab, setTab] = useState<StudioTab>("workspace");
  const [selectedAssetId, setSelectedAssetId] = useState("");

  return (
    <section className={`studio-drawer ${open ? "open" : "collapsed"}`}>
      <header className="studio-header">
        <strong>Studio</strong>
        <button type="button" onClick={() => setOpen((v) => !v)}>
          {open ? "Hide" : "Open"}
        </button>
      </header>

      {open && (
        <>
          <nav className="studio-tabs">
            {(
              [
                ["workspace", "Workspace"],
                ["consent", "Consent"],
                ["relationships", "Relationships"],
                ["media", "Upload"],
                ["provenance", "Provenance"],
                ["chat", "Chat & Voice"],
              ] as const
            ).map(([key, label]) => (
              <button
                key={key}
                type="button"
                className={tab === key ? "active" : ""}
                onClick={() => setTab(key)}
              >
                {label}
              </button>
            ))}
          </nav>

          <div className="studio-body">
            {tab === "workspace" && (
              <WorkspacePanel
                userId={userId}
                workspaceId={workspaceId}
                agentId={agentId}
                onUserChange={onUserChange}
                onWorkspaceChange={onWorkspaceChange}
                onAgentChange={onAgentChange}
              />
            )}
            {tab === "consent" && (
              <ConsentPanel userId={userId} workspaceId={workspaceId} agentId={agentId} />
            )}
            {tab === "relationships" && (
              <RelationshipsPanel userId={userId} workspaceId={workspaceId} agentId={agentId} />
            )}
            {tab === "media" && (
              <MediaUploadPanel
                userId={userId}
                workspaceId={workspaceId}
                agentId={agentId}
                onAssetCompleted={(assetId) => {
                  setSelectedAssetId(assetId);
                }}
                onAvatarReady={onAvatarReady}
              />
            )}
            {tab === "provenance" && (
              <ProvenancePanel
                userId={userId}
                workspaceId={workspaceId}
                agentId={agentId}
                selectedAssetId={selectedAssetId}
                onSelectAsset={setSelectedAssetId}
              />
            )}
            {tab === "chat" && (
              <ConversationPanel
                userId={userId}
                workspaceId={workspaceId}
                agentId={agentId}
                portraitPlayer={portraitPlayer}
                fallback2d={fallback2d}
              />
            )}
          </div>
        </>
      )}
    </section>
  );
}
