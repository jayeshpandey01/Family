import { useEffect, useState } from "react";
import type { CameraPreset } from "../controllers/CameraController";
import type { PerformanceTier } from "../controllers/PerformanceManager";
import {
  enqueuePingJob,
  fetchHealthReady,
  type HealthReadyResponse,
  type PingJobResponse,
} from "../lib/api";

interface HealthHudProps {
  tier: PerformanceTier;
  onTierChange: (tier: PerformanceTier) => void;
  onCameraPreset?: (preset: Exclude<CameraPreset, "focus_object"> | "reset") => void;
  onLoadAvatarUrl?: (url: string | null) => void;
  avatarLoadError?: string | null;
}

export function HealthHud({
  tier,
  onTierChange,
  onCameraPreset,
  onLoadAvatarUrl,
  avatarLoadError,
}: HealthHudProps) {
  const [health, setHealth] = useState<HealthReadyResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [pingResult, setPingResult] = useState<PingJobResponse | null>(null);
  const [pinging, setPinging] = useState(false);
  const [avatarUrlInput, setAvatarUrlInput] = useState("");

  useEffect(() => {
    let active = true;

    const load = async () => {
      try {
        const data = await fetchHealthReady();
        if (active) {
          setHealth(data);
          setError(null);
        }
      } catch (err) {
        if (active) {
          setError(err instanceof Error ? err.message : "API unreachable");
        }
      }
    };

    void load();
    const interval = setInterval(() => void load(), 10000);
    return () => {
      active = false;
      clearInterval(interval);
    };
  }, []);

  const handlePing = async () => {
    setPinging(true);
    try {
      const res = await enqueuePingJob("hud-check");
      setPingResult(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to enqueue ping job");
    } finally {
      setPinging(false);
    }
  };

  return (
    <aside className="hud-panel">
      <div className="hud-header">
        <h1>Personal AI World</h1>
        <span className={`badge ${health?.status === "ready" ? "ok" : "warn"}`}>
          {error ? "offline" : health?.status ?? "checking"}
        </span>
      </div>

      {error && <p className="hud-error">{error}</p>}

      {health && (
        <ul className="dep-list">
          {Object.entries(health.dependencies).map(([name, info]) => (
            <li key={name}>
              <span>{name}</span>
              <span className={info.status === "healthy" ? "ok-text" : "err-text"}>
                {info.status} ({info.latency_ms} ms)
              </span>
            </li>
          ))}
        </ul>
      )}

      <div className="hud-controls">
        <label>
          Render Tier
          <select value={tier} onChange={(e) => onTierChange(e.target.value as PerformanceTier)}>
            <option value="desktop_60fps">Desktop 60 FPS</option>
            <option value="mobile_30fps">Mobile 30 FPS</option>
            <option value="fallback_2d">Fallback 2D</option>
          </select>
        </label>

        {onCameraPreset && (
          <div className="panel-row">
            <button type="button" onClick={() => onCameraPreset("portrait_bust")}>
              Bust
            </button>
            <button type="button" onClick={() => onCameraPreset("full_body")}>
              Full
            </button>
            <button type="button" onClick={() => onCameraPreset("reset")}>
              Reset
            </button>
          </div>
        )}

        {onLoadAvatarUrl && (
          <div className="panel-row">
            <input
              value={avatarUrlInput}
              onChange={(e) => setAvatarUrlInput(e.target.value)}
              placeholder=".vrm or .glb URL"
            />
            <button
              type="button"
              onClick={() => onLoadAvatarUrl(avatarUrlInput.trim() || null)}
            >
              Load
            </button>
          </div>
        )}

        {avatarLoadError && <p className="hud-error">{avatarLoadError}</p>}

        <button type="button" onClick={handlePing} disabled={pinging}>
          {pinging ? "Queueing..." : "Trigger Ping Job"}
        </button>
      </div>

      {pingResult && (
        <p className="ping-result">
          Queued <code>{pingResult.job_id.slice(0, 8)}</code>
        </p>
      )}
    </aside>
  );
}
