import { useEffect, useMemo, useState } from "react";
import { HealthHud } from "./components/HealthHud";
import { Portrait2DCanvas } from "./components/Portrait2DCanvas";
import { StudioDrawer } from "./components/StudioDrawer";
import { WorldCanvas } from "./components/WorldCanvas";
import { AvatarController } from "./controllers/AvatarController";
import { CameraController, type CameraPreset } from "./controllers/CameraController";
import { EnvironmentManager } from "./controllers/EnvironmentManager";
import { PerformanceManager, type PerformanceTier } from "./controllers/PerformanceManager";
import { SceneManager } from "./controllers/SceneManager";
import { getAvatarManifest } from "./lib/api";
import { Portrait2DPlayer } from "./lib/portraitPlayer";

const LS_USER = "paw_user_id";
const LS_WORKSPACE = "paw_workspace_id";
const LS_AGENT = "paw_agent_id";
const DEFAULT_AVATAR_URL = "/default_avatar.vrm";

export function App() {
  const perfManager = useMemo(() => new PerformanceManager(), []);
  const sceneManager = useMemo(() => new SceneManager(), []);
  const avatarController = useMemo(() => new AvatarController(), []);
  const cameraController = useMemo(() => new CameraController(), []);
  const environmentManager = useMemo(() => new EnvironmentManager(), []);
  const portraitPlayer = useMemo(() => new Portrait2DPlayer(), []);

  const [tier, setTier] = useState<PerformanceTier>(() => perfManager.getTier());
  const [userId, setUserId] = useState(() => localStorage.getItem(LS_USER) ?? "");
  const [workspaceId, setWorkspaceId] = useState(() => localStorage.getItem(LS_WORKSPACE) ?? "");
  const [agentId, setAgentId] = useState(() => localStorage.getItem(LS_AGENT) ?? "");
  const [avatarUrl, setAvatarUrl] = useState<string | null>(DEFAULT_AVATAR_URL);
  const [avatarLoadError, setAvatarLoadError] = useState<string | null>(null);

  const handleUserChange = (id: string) => {
    setUserId(id);
    localStorage.setItem(LS_USER, id);
  };

  const handleWorkspaceChange = (id: string) => {
    setWorkspaceId(id);
    localStorage.setItem(LS_WORKSPACE, id);
  };

  const handleAgentChange = (id: string) => {
    setAgentId(id);
    localStorage.setItem(LS_AGENT, id);
  };

  useEffect(() => {
    if (!userId || !workspaceId || !agentId) {
      setAvatarUrl(DEFAULT_AVATAR_URL);
      return;
    }

    let cancelled = false;
    void getAvatarManifest(userId, workspaceId, agentId)
      .then((manifest) => {
        if (cancelled) return;
        if (manifest.status === "ready" && manifest.avatar_url) {
          setAvatarUrl(manifest.avatar_url);
          setAvatarLoadError(null);
        } else {
          setAvatarUrl(DEFAULT_AVATAR_URL);
        }
      })
      .catch(() => {
        if (!cancelled) {
          setAvatarUrl(DEFAULT_AVATAR_URL);
        }
      });

    return () => {
      cancelled = true;
    };
  }, [userId, workspaceId, agentId]);

  const handleTierChange = (nextTier: PerformanceTier) => {
    perfManager.setTier(nextTier);
    sceneManager.bindPerformancePreset(perfManager.getPreset());
    setTier(nextTier);
  };

  const handleCameraPreset = (preset: Exclude<CameraPreset, "focus_object"> | "reset") => {
    if (preset === "reset") {
      cameraController.reset();
    } else {
      cameraController.setPreset(preset);
    }
  };

  const preset = perfManager.getPreset();
  const sceneConfig = sceneManager.getConfig();

  return (
    <main className="app-shell">
      {tier === "fallback_2d" ? (
        <Portrait2DCanvas player={portraitPlayer} />
      ) : (
        <WorldCanvas
          preset={preset}
          sceneConfig={sceneConfig}
          avatarUrl={avatarUrl}
          avatarController={avatarController}
          cameraController={cameraController}
          environmentManager={environmentManager}
          performanceManager={perfManager}
          onAvatarLoadError={setAvatarLoadError}
        />
      )}
      <HealthHud
        tier={tier}
        onTierChange={handleTierChange}
        onCameraPreset={handleCameraPreset}
        onLoadAvatarUrl={(url) => setAvatarUrl(url || DEFAULT_AVATAR_URL)}
        avatarLoadError={avatarLoadError}
      />
      <StudioDrawer
        userId={userId}
        workspaceId={workspaceId}
        agentId={agentId}
        onUserChange={handleUserChange}
        onWorkspaceChange={handleWorkspaceChange}
        onAgentChange={handleAgentChange}
        onAvatarReady={(url) => {
          setAvatarUrl(url);
          setAvatarLoadError(null);
        }}
        portraitPlayer={portraitPlayer}
        fallback2d={tier === "fallback_2d"}
      />
    </main>
  );
}

export default App;
