export const OCULUS_VISEMES = [
  "viseme_sil",
  "viseme_PP",
  "viseme_FF",
  "viseme_TH",
  "viseme_DD",
  "viseme_kk",
  "viseme_CH",
  "viseme_SS",
  "viseme_nn",
  "viseme_RR",
  "viseme_aa",
  "viseme_E",
  "viseme_I",
  "viseme_O",
  "viseme_U",
] as const;

export type OculusViseme = (typeof OCULUS_VISEMES)[number];
export type VrmVisemeName = "aa" | "ih" | "ou" | "ee" | "oh";

const OCULUS_TO_VRM: Record<OculusViseme, Partial<Record<VrmVisemeName, number>>> = {
  viseme_sil: {},
  viseme_PP: { ou: 0.15 },
  viseme_FF: { ih: 0.25 },
  viseme_TH: { ih: 0.3, ee: 0.2 },
  viseme_DD: { aa: 0.3, ih: 0.2 },
  viseme_kk: { aa: 0.4, oh: 0.2 },
  viseme_CH: { ee: 0.5, ih: 0.3 },
  viseme_SS: { ee: 0.6 },
  viseme_nn: { ih: 0.35 },
  viseme_RR: { ou: 0.45 },
  viseme_aa: { aa: 0.95 },
  viseme_E: { ee: 0.85 },
  viseme_I: { ih: 0.9 },
  viseme_O: { oh: 0.9 },
  viseme_U: { ou: 0.95 },
};

export interface TimedVisemeCue {
  startMs: number;
  endMs: number;
  viseme: OculusViseme;
  weight?: number;
}

export interface VisemeSink {
  setVrmViseme?: (name: VrmVisemeName, weight: number) => void;
  setOculusViseme?: (name: OculusViseme, weight: number) => void;
}

export class LipSyncController {
  private currentOculus: Record<OculusViseme, number>;
  private targetOculus: Record<OculusViseme, number>;
  private timedCues: TimedVisemeCue[] = [];
  private timelineElapsedMs = 0;
  private isPlayingTimeline = false;
  private readonly smoothingSpeed = 18;

  constructor() {
    this.currentOculus = this.createZeroOculus();
    this.targetOculus = this.createZeroOculus();
  }

  private createZeroOculus(): Record<OculusViseme, number> {
    const out = {} as Record<OculusViseme, number>;
    for (const v of OCULUS_VISEMES) {
      out[v] = 0;
    }
    out.viseme_sil = 1;
    return out;
  }

  public applyVisemeWeights(weights: Partial<Record<OculusViseme, number>>): void {
    this.isPlayingTimeline = false;
    for (const v of OCULUS_VISEMES) {
      this.targetOculus[v] = Math.max(0, Math.min(1, weights[v] ?? 0));
    }
  }

  public speakTimedVisemes(cues: TimedVisemeCue[]): void {
    this.timedCues = [...cues].sort((a, b) => a.startMs - b.startMs);
    this.timelineElapsedMs = 0;
    this.isPlayingTimeline = this.timedCues.length > 0;
    if (!this.isPlayingTimeline) {
      this.resetToSilence();
    }
  }

  public resetToSilence(): void {
    this.isPlayingTimeline = false;
    this.timedCues = [];
    this.timelineElapsedMs = 0;
    this.targetOculus = this.createZeroOculus();
    this.currentOculus = this.createZeroOculus();
  }

  public getVrmWeights(): Record<VrmVisemeName, number> {
    const vrm: Record<VrmVisemeName, number> = { aa: 0, ih: 0, ou: 0, ee: 0, oh: 0 };
    for (const oculus of OCULUS_VISEMES) {
      const w = this.currentOculus[oculus];
      if (w <= 0.001) continue;
      const mapping = OCULUS_TO_VRM[oculus];
      for (const [k, scale] of Object.entries(mapping) as [VrmVisemeName, number][]) {
        vrm[k] = Math.min(1, Math.max(vrm[k], w * scale));
      }
    }
    return vrm;
  }

  public getOculusWeights(): Record<OculusViseme, number> {
    return { ...this.currentOculus };
  }

  public update(deltaSec: number, sink?: VisemeSink): void {
    if (this.isPlayingTimeline) {
      this.timelineElapsedMs += Math.max(deltaSec, 0) * 1000;
      const active = this.timedCues.find(
        (c) => this.timelineElapsedMs >= c.startMs && this.timelineElapsedMs <= c.endMs
      );
      if (active) {
        for (const v of OCULUS_VISEMES) {
          this.targetOculus[v] = v === active.viseme ? (active.weight ?? 1) : 0;
        }
      } else {
        const lastEnd = this.timedCues[this.timedCues.length - 1]?.endMs ?? 0;
        if (this.timelineElapsedMs > lastEnd) {
          this.resetToSilence();
        } else {
          this.targetOculus = this.createZeroOculus();
        }
      }
    }

    const alpha = 1 - Math.exp(-this.smoothingSpeed * Math.min(Math.max(deltaSec, 0), 0.1));
    for (const v of OCULUS_VISEMES) {
      this.currentOculus[v] += (this.targetOculus[v] - this.currentOculus[v]) * alpha;
      sink?.setOculusViseme?.(v, this.currentOculus[v]);
    }

    if (sink?.setVrmViseme) {
      const vrmWeights = this.getVrmWeights();
      for (const [name, weight] of Object.entries(vrmWeights) as [VrmVisemeName, number][]) {
        sink.setVrmViseme(name, weight);
      }
    }
  }
}
