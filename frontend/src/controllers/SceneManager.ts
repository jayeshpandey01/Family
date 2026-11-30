import type { PerformancePreset } from "./PerformanceManager";

export type RoomPreset = "studio_neutral" | "living_room_draft";

export interface SceneConfig {
  roomPreset: RoomPreset;
  backgroundColor: string;
  fogColor: string;
  fogNear: number;
  fogFar: number;
  ambientIntensity: number;
  keyLightIntensity: number;
  fillLightIntensity: number;
  shadowsEnabled: boolean;
}

const ROOM_DEFAULTS: Record<RoomPreset, Omit<SceneConfig, "shadowsEnabled">> = {
  studio_neutral: {
    roomPreset: "studio_neutral",
    backgroundColor: "#0b1120",
    fogColor: "#0b1120",
    fogNear: 8,
    fogFar: 22,
    ambientIntensity: 0.65,
    keyLightIntensity: 1.4,
    fillLightIntensity: 0.4,
  },
  living_room_draft: {
    roomPreset: "living_room_draft",
    backgroundColor: "#141218",
    fogColor: "#141218",
    fogNear: 7,
    fogFar: 20,
    ambientIntensity: 0.75,
    keyLightIntensity: 1.25,
    fillLightIntensity: 0.55,
  },
};

export class SceneManager {
  private config: SceneConfig;

  constructor(initialConfig?: Partial<SceneConfig>) {
    const preset = initialConfig?.roomPreset ?? "studio_neutral";
    this.config = {
      ...ROOM_DEFAULTS[preset],
      shadowsEnabled: true,
      ...initialConfig,
    };
  }

  public getConfig(): SceneConfig {
    return this.config;
  }

  public setRoomPreset(roomPreset: RoomPreset): void {
    this.config = {
      ...ROOM_DEFAULTS[roomPreset],
      shadowsEnabled: this.config.shadowsEnabled,
    };
  }

  public bindPerformancePreset(preset: PerformancePreset): void {
    this.config = {
      ...this.config,
      shadowsEnabled: preset.shadows,
    };
  }

  public updateConfig(patch: Partial<SceneConfig>): void {
    this.config = { ...this.config, ...patch };
  }
}
