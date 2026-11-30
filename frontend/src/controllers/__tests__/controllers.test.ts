import { describe, expect, it } from "vitest";
import { AvatarController } from "../AvatarController";
import { CameraController } from "../CameraController";
import { EnvironmentManager } from "../EnvironmentManager";
import { FacialController } from "../FacialController";
import { LipSyncController } from "../LipSyncController";
import { PerformanceManager } from "../PerformanceManager";

describe("PerformanceManager", () => {
  it("steps down dpr and shadows when frame budget is exceeded", () => {
    const perf = new PerformanceManager("desktop_60fps");
    expect(perf.getPreset().shadows).toBe(true);
    expect(perf.shouldStepDown()).toBe(false);

    // 40 frames at 40ms (~25 FPS) exceeds 16.6ms * 1.35 budget
    for (let i = 0; i < 40; i += 1) {
      perf.recordFrame(0.04);
    }
    expect(perf.shouldStepDown()).toBe(true);
    expect(perf.getPreset().shadows).toBe(false);
    expect(perf.getAverageFps()).toBeLessThan(30);
  });
});

describe("FacialController", () => {
  it("damps mood expressions and runs procedural blink curve", () => {
    const facial = new FacialController();
    facial.setExpression("happy", 0.8);

    const seen: Record<string, number> = {};
    for (let i = 0; i < 40; i += 1) {
      facial.update(0.05, {
        setVrmExpression: (name, weight) => {
          seen[name] = weight;
        },
      });
    }
    expect(seen.happy).toBeGreaterThan(0.75);
    expect(seen.sad).toBeCloseTo(0, 3);

    // Advance enough time (5.5s) to trigger at least one blink curve
    let sawBlink = false;
    for (let i = 0; i < 200; i += 1) {
      facial.update(0.03, {
        setVrmExpression: (name, weight) => {
          if (name === "blink" && weight > 0.2) sawBlink = true;
        },
      });
    }
    expect(sawBlink).toBe(true);
  });
});

describe("LipSyncController", () => {
  it("maps Oculus visemes to VRM presets and resets on silence", () => {
    const lipsync = new LipSyncController();
    lipsync.applyVisemeWeights({ viseme_aa: 1.0, viseme_O: 0.5 });

    for (let i = 0; i < 25; i += 1) {
      lipsync.update(0.03);
    }
    const vrm = lipsync.getVrmWeights();
    expect(vrm.aa).toBeGreaterThan(0.8);
    expect(vrm.oh).toBeGreaterThan(0.35);

    lipsync.resetToSilence();
    expect(lipsync.getVrmWeights().aa).toBe(0);
    expect(lipsync.getOculusWeights().viseme_sil).toBe(1);
  });
});

describe("AvatarController AllowlistedAction dispatch", () => {
  it("routes expression, look_at, and focus_object actions", () => {
    const avatar = new AvatarController();
    const camera = new CameraController();
    const env = new EnvironmentManager();
    env.registerFocusObject("photo_frame_1", [1.5, 1.2, -0.5]);
    avatar.attachSceneContext(camera, env);

    avatar.handleAllowlistedAction({
      action_type: "expression",
      mood: "curious",
      intensity: 0.9,
      duration_ms: 1000,
    });
    expect(avatar.getState().expression).toBe("curious");

    avatar.handleAllowlistedAction({
      action_type: "focus_object",
      object_id: "photo_frame_1",
    });
    expect(camera.getPreset()).toBe("focus_object");
    expect(avatar.getState().lookAtTarget).toEqual([1.5, 1.2, -0.5]);
  });
});
