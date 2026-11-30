import * as THREE from "three";
import type { VRM } from "@pixiv/three-vrm";
import { TalkingHead } from "@met4citizen/talkinghead";
import type { AssetLoaderFactory } from "../lib/gltfLoader";
import type { AllowlistedAction } from "../lib/ws";
import { AnimationController } from "./AnimationController";
import type { CameraController } from "./CameraController";
import type { EnvironmentManager } from "./EnvironmentManager";
import { FacialController, type MoodName } from "./FacialController";
import { LipSyncController } from "./LipSyncController";

export type AvatarDriverKind = "none" | "vrm" | "talkinghead";

export interface AvatarDriver {
  readonly kind: AvatarDriverKind;
  load(url: string): Promise<void>;
  update(deltaSec: number): void;
  dispose(): void;
}

export class VrmAvatarDriver implements AvatarDriver {
  public readonly kind: AvatarDriverKind = "vrm";
  private vrm: VRM | null = null;
  private lookAtObject = new THREE.Object3D();

  constructor(
    private readonly scene: THREE.Scene,
    private readonly loaderFactory: AssetLoaderFactory,
    private readonly facial: FacialController,
    private readonly lipsync: LipSyncController,
    private readonly animation: AnimationController
  ) {}

  public async load(url: string): Promise<void> {
    this.dispose();
    const vrm = await this.loaderFactory.loadVrm(url);
    this.vrm = vrm;
    if (vrm.lookAt) {
      this.scene.add(this.lookAtObject);
      vrm.lookAt.target = this.lookAtObject;
    }
    this.scene.add(vrm.scene);
    this.animation.bindRoot(vrm.scene);
  }

  public getVrm(): VRM | null {
    return this.vrm;
  }

  public update(deltaSec: number): void {
    if (!this.vrm) return;
    const exprMgr = this.vrm.expressionManager;

    this.facial.update(deltaSec, {
      setVrmExpression: (name, weight) => {
        exprMgr?.setValue(name, weight);
      },
      setVrmLookAtTarget: (target) => {
        this.lookAtObject.position.copy(target);
      },
    });

    this.lipsync.update(deltaSec, {
      setVrmViseme: (name, weight) => {
        exprMgr?.setValue(name, weight);
      },
    });

    this.animation.update(deltaSec);
    // @pixiv/three-vrm expects delta in SECONDS
    this.vrm.update(deltaSec);
  }

  public dispose(): void {
    this.animation.dispose();
    if (this.vrm) {
      this.scene.remove(this.vrm.scene);
      this.loaderFactory.disposeScene(this.vrm.scene);
      this.vrm = null;
    }
    if (this.lookAtObject.parent) {
      this.lookAtObject.parent.remove(this.lookAtObject);
    }
  }
}

export class TalkingHeadAvatarDriver implements AvatarDriver {
  public readonly kind: AvatarDriverKind = "talkinghead";
  private head: TalkingHead | null = null;

  constructor(
    private readonly scene: THREE.Scene,
    private readonly camera: THREE.Camera,
    private readonly facial: FacialController,
    private readonly lipsync: LipSyncController
  ) {}

  public async load(url: string): Promise<void> {
    this.dispose();
    const head = new TalkingHead(null, {
      avatarOnly: true,
      avatarOnlyCamera: this.camera,
      dracoEnabled: true,
      dracoPath: "/decoders/draco/",
    });
    await head.showAvatar({ url, avatarMood: "neutral" });
    if (head.armature) {
      this.scene.add(head.armature);
    }
    this.head = head;
  }

  public update(deltaSec: number): void {
    if (!this.head) return;
    this.facial.update(deltaSec, {
      setTalkingHeadMood: (mood) => {
        this.head?.setMood(mood);
      },
      setTalkingHeadLookAt: () => {
        this.head?.lookAtCamera(200);
      },
    });
    this.lipsync.update(deltaSec, {
      setOculusViseme: (name, weight) => {
        const entry = this.head?.mtAvatar?.[name];
        if (entry) {
          entry.value = weight;
        }
      },
    });
    // @met4citizen/talkinghead expects delta in MILLISECONDS
    this.head.animate(deltaSec * 1000);
  }

  public playGesture(clip: string, loop: boolean): void {
    if (!this.head) return;
    if (clip === "idle") {
      this.head.stopGesture(250);
    } else {
      this.head.playGesture(clip, loop ? 60 : 2.5);
    }
  }

  public dispose(): void {
    if (this.head) {
      if (this.head.armature) {
        this.scene.remove(this.head.armature);
      }
      this.head.dispose();
      this.head = null;
    }
  }
}

export interface AvatarState {
  avatarId: string;
  avatarUrl: string | null;
  driverKind: AvatarDriverKind;
  expression: MoodName;
  lookAtTarget: [number, number, number];
  isSpeaking: boolean;
}

export class AvatarController {
  public readonly facial = new FacialController();
  public readonly lipsync = new LipSyncController();
  public readonly animation = new AnimationController();

  private driver: AvatarDriver | null = null;
  private cameraController: CameraController | null = null;
  private environmentManager: EnvironmentManager | null = null;
  private state: AvatarState;

  constructor(avatarId = "reference-avatar") {
    this.state = {
      avatarId,
      avatarUrl: null,
      driverKind: "none",
      expression: "neutral",
      lookAtTarget: [0, 1.5, 2],
      isSpeaking: false,
    };
  }

  public attachSceneContext(
    cameraController: CameraController,
    environmentManager: EnvironmentManager
  ): void {
    this.cameraController = cameraController;
    this.environmentManager = environmentManager;
  }

  public getState(): AvatarState {
    return this.state;
  }

  public hasLoadedAvatar(): boolean {
    return this.driver !== null;
  }

  public async loadAvatar(
    url: string,
    scene: THREE.Scene,
    camera: THREE.Camera,
    loaderFactory: AssetLoaderFactory
  ): Promise<AvatarDriverKind> {
    this.disposeDriver();
    const isVrm = /\.vrm(\?|$)/i.test(url);
    const driver: AvatarDriver = isVrm
      ? new VrmAvatarDriver(scene, loaderFactory, this.facial, this.lipsync, this.animation)
      : new TalkingHeadAvatarDriver(scene, camera, this.facial, this.lipsync);

    await driver.load(url);
    this.driver = driver;
    this.state = {
      ...this.state,
      avatarUrl: url,
      driverKind: driver.kind,
    };
    return driver.kind;
  }

  public handleAllowlistedAction(action: AllowlistedAction): void {
    switch (action.action_type) {
      case "expression": {
        this.setExpression(action.mood, action.intensity);
        break;
      }
      case "look_at": {
        if (action.target === "camera") {
          this.lookAt([0, 1.55, 2.0]);
        } else if (action.target === "user") {
          this.lookAt([0, 1.5, 1.8]);
        } else if (action.target === "object" && action.object_id) {
          const objTarget = this.environmentManager?.getFocusTarget(action.object_id);
          if (objTarget) {
            this.lookAt([objTarget.x, objTarget.y, objTarget.z]);
          }
        }
        break;
      }
      case "animation": {
        if (this.driver instanceof TalkingHeadAvatarDriver) {
          this.driver.playGesture(action.clip, action.loop);
        } else {
          this.animation.play(action.clip, action.loop);
        }
        break;
      }
      case "focus_object": {
        const target = this.environmentManager?.getFocusTarget(action.object_id);
        if (target) {
          this.lookAt([target.x, target.y, target.z]);
          this.cameraController?.focusObject(target);
        }
        break;
      }
    }
  }

  public setExpression(expression: MoodName, intensity = 0.75): void {
    this.facial.setExpression(expression, intensity);
    this.state = { ...this.state, expression };
  }

  public lookAt(target: [number, number, number]): void {
    this.facial.setLookAt(target);
    this.state = { ...this.state, lookAtTarget: target };
  }

  public setSpeaking(isSpeaking: boolean): void {
    this.state = { ...this.state, isSpeaking };
    if (!isSpeaking) {
      this.lipsync.resetToSilence();
    }
  }

  public update(deltaSec: number): void {
    if (this.driver) {
      this.driver.update(deltaSec);
    } else {
      this.facial.update(deltaSec);
      this.lipsync.update(deltaSec);
    }
  }

  public disposeDriver(): void {
    this.driver?.dispose();
    this.driver = null;
    this.state = {
      ...this.state,
      avatarUrl: null,
      driverKind: "none",
    };
  }
}
