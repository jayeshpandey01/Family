export type PerformanceTier = "desktop_60fps" | "mobile_30fps" | "fallback_2d";

export interface PerformancePreset {
  tier: PerformanceTier;
  targetFps: number;
  dpr: [number, number];
  antialias: boolean;
  shadows: boolean;
}

const PRESETS: Record<PerformanceTier, PerformancePreset> = {
  desktop_60fps: {
    tier: "desktop_60fps",
    targetFps: 60,
    dpr: [1, 2],
    antialias: true,
    shadows: true,
  },
  mobile_30fps: {
    tier: "mobile_30fps",
    targetFps: 30,
    dpr: [1, 1.5],
    antialias: true,
    shadows: false,
  },
  fallback_2d: {
    tier: "fallback_2d",
    targetFps: 30,
    dpr: [1, 1],
    antialias: false,
    shadows: false,
  },
};

export class PerformanceManager {
  private currentTier: PerformanceTier;
  private frameTimesMs: number[] = [];
  private readonly windowSize = 60;
  private stepDownActive = false;

  constructor(initialTier?: PerformanceTier) {
    this.currentTier = initialTier ?? this.detectDefaultTier();
  }

  public detectDefaultTier(): PerformanceTier {
    if (typeof navigator === "undefined") {
      return "desktop_60fps";
    }
    const isMobile = /Android|iPhone|iPad|iPod/i.test(navigator.userAgent);
    return isMobile ? "mobile_30fps" : "desktop_60fps";
  }

  public getTier(): PerformanceTier {
    return this.currentTier;
  }

  public setTier(tier: PerformanceTier): void {
    this.currentTier = tier;
    this.frameTimesMs = [];
    this.stepDownActive = false;
  }

  public getPreset(): PerformancePreset {
    const base = PRESETS[this.currentTier];
    if (!this.stepDownActive) {
      return base;
    }
    return {
      ...base,
      dpr: [base.dpr[0], Math.max(base.dpr[0], base.dpr[1] - 0.5)],
      shadows: false,
    };
  }

  public recordFrame(deltaSec: number): void {
    if (deltaSec <= 0 || !Number.isFinite(deltaSec)) return;
    const ms = Math.min(deltaSec * 1000, 250);
    this.frameTimesMs.push(ms);
    if (this.frameTimesMs.length > this.windowSize) {
      this.frameTimesMs.shift();
    }
    if (this.frameTimesMs.length >= 30) {
      const budgetMs = 1000 / PRESETS[this.currentTier].targetFps;
      const avgMs = this.getAverageFrameTimeMs();
      this.stepDownActive = avgMs > budgetMs * 1.35;
    }
  }

  public getAverageFrameTimeMs(): number {
    if (this.frameTimesMs.length === 0) return 0;
    const sum = this.frameTimesMs.reduce((acc, v) => acc + v, 0);
    return sum / this.frameTimesMs.length;
  }

  public getAverageFps(): number {
    const avgMs = this.getAverageFrameTimeMs();
    return avgMs > 0 ? Math.round(1000 / avgMs) : PRESETS[this.currentTier].targetFps;
  }

  public shouldStepDown(): boolean {
    return this.stepDownActive;
  }
}
