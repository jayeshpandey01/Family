declare module "@met4citizen/talkinghead" {
  import type * as THREE from "three";

  export interface TalkingHeadOptions {
    avatarOnly?: boolean;
    avatarOnlyCamera?: THREE.Camera;
    dracoEnabled?: boolean;
    dracoPath?: string;
    lipsyncModules?: string[];
  }

  export interface TalkingHeadAvatarConfig {
    url: string;
    body?: "M" | "F";
    avatarMood?: string;
    lipsyncLang?: string;
  }

  export class TalkingHead {
    public armature: THREE.Object3D | null;
    public mtAvatar: Record<string, { value: number }> | null;
    constructor(node: HTMLElement | null, options?: TalkingHeadOptions);
    showAvatar(config: TalkingHeadAvatarConfig, onprogress?: (ev: ProgressEvent) => void): Promise<void>;
    animate(deltaMs: number): void;
    setMood(mood: string): void;
    lookAtCamera(t?: number): void;
    playGesture(name: string, dur?: number, mirror?: boolean, ms?: number): void;
    stopGesture(ms?: number): void;
    dispose(): void;
  }
}
