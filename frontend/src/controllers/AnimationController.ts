import * as THREE from "three";
import type { VRM } from "@pixiv/three-vrm";
import { createVRMAnimationClip, type VRMAnimation } from "@pixiv/three-vrm-animation";

export type AvatarClipName = "idle" | "nod" | "head_shake" | "wave" | "thinking";

export class AnimationController {
  private mixer: THREE.AnimationMixer | null = null;
  private actions = new Map<string, THREE.AnimationAction>();
  private activeAction: THREE.AnimationAction | null = null;
  private activeClipName: string | null = null;

  public bindRoot(root: THREE.Object3D): void {
    this.dispose();
    this.mixer = new THREE.AnimationMixer(root);
  }

  public registerGltfClips(clips: THREE.AnimationClip[]): void {
    if (!this.mixer) return;
    for (const clip of clips) {
      const action = this.mixer.clipAction(clip);
      this.actions.set(clip.name, action);
    }
  }

  public registerVrmAnimation(name: string, vrmAnimation: VRMAnimation, vrm: VRM): void {
    if (!this.mixer) {
      this.bindRoot(vrm.scene);
    }
    if (!this.mixer) return;
    const clip = createVRMAnimationClip(vrmAnimation, vrm);
    const action = this.mixer.clipAction(clip);
    this.actions.set(name, action);
  }

  public play(clipName: AvatarClipName | string, loop = true, fadeSec = 0.25): boolean {
    const next = this.actions.get(clipName);
    if (!next) {
      return false;
    }
    next.reset();
    next.setLoop(loop ? THREE.LoopRepeat : THREE.LoopOnce, loop ? Infinity : 1);
    next.clampWhenFinished = !loop;
    if (this.activeAction && this.activeAction !== next) {
      this.activeAction.crossFadeTo(next, fadeSec, true);
    }
    next.play();
    this.activeAction = next;
    this.activeClipName = clipName;
    return true;
  }

  public getActiveClip(): string | null {
    return this.activeClipName;
  }

  public update(deltaSec: number): void {
    this.mixer?.update(Math.max(deltaSec, 0));
  }

  public dispose(): void {
    this.mixer?.stopAllAction();
    this.actions.clear();
    this.activeAction = null;
    this.activeClipName = null;
    this.mixer = null;
  }
}
