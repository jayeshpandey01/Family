import * as THREE from "three";
import type { OrbitControls as OrbitControlsImpl } from "three-stdlib";

export type CameraPreset = "portrait_bust" | "full_body" | "focus_object";

interface CameraPose {
  position: THREE.Vector3;
  target: THREE.Vector3;
}

const CAMERA_POSES: Record<Exclude<CameraPreset, "focus_object">, CameraPose> = {
  portrait_bust: {
    position: new THREE.Vector3(0, 1.48, 1.55),
    target: new THREE.Vector3(0, 1.42, 0),
  },
  full_body: {
    position: new THREE.Vector3(0, 1.45, 3.6),
    target: new THREE.Vector3(0, 0.95, 0),
  },
};

export class CameraController {
  private currentPreset: CameraPreset = "full_body";
  private desiredPosition = CAMERA_POSES.full_body.position.clone();
  private desiredTarget = CAMERA_POSES.full_body.target.clone();
  private isUserDragging = false;
  private isTransitioning = false;
  private readonly dampingSpeed = 5.5;

  public getPreset(): CameraPreset {
    return this.currentPreset;
  }

  public setUserDragging(dragging: boolean): void {
    this.isUserDragging = dragging;
    if (dragging) {
      this.isTransitioning = false;
    }
  }

  public setPreset(preset: Exclude<CameraPreset, "focus_object">): void {
    this.currentPreset = preset;
    this.desiredPosition.copy(CAMERA_POSES[preset].position);
    this.desiredTarget.copy(CAMERA_POSES[preset].target);
    this.isTransitioning = true;
  }

  public focusObject(targetPos: THREE.Vector3, distance = 1.6): void {
    this.currentPreset = "focus_object";
    this.desiredTarget.copy(targetPos);
    this.desiredPosition.set(targetPos.x, targetPos.y + 0.15, targetPos.z + distance);
    this.isTransitioning = true;
  }

  public reset(): void {
    this.setPreset("full_body");
  }

  public update(
    camera: THREE.Camera,
    controls: OrbitControlsImpl | null,
    deltaSec: number
  ): void {
    if (this.isUserDragging || !this.isTransitioning) {
      return;
    }
    const alpha = 1 - Math.exp(-this.dampingSpeed * Math.min(deltaSec, 0.1));
    camera.position.lerp(this.desiredPosition, alpha);
    if (controls) {
      controls.target.lerp(this.desiredTarget, alpha);
      controls.update();
    } else {
      camera.lookAt(this.desiredTarget);
    }

    const posDone = camera.position.distanceTo(this.desiredPosition) < 0.01;
    const tgtDone = !controls || controls.target.distanceTo(this.desiredTarget) < 0.01;
    if (posDone && tgtDone) {
      this.isTransitioning = false;
    }
  }
}
