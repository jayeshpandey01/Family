import * as THREE from "three";
import type { AssetLoaderFactory } from "../lib/gltfLoader";

export class EnvironmentManager {
  private roomGroup: THREE.Group | null = null;
  private focusObjects = new Map<string, THREE.Vector3>();
  private disposeFn: ((root: THREE.Object3D) => void) | null = null;

  public registerFocusObject(objectId: string, position: THREE.Vector3 | [number, number, number]): void {
    const vec = Array.isArray(position)
      ? new THREE.Vector3(position[0], position[1], position[2])
      : position.clone();
    this.focusObjects.set(objectId, vec);
  }

  public getFocusTarget(objectId: string): THREE.Vector3 | null {
    return this.focusObjects.get(objectId)?.clone() ?? null;
  }

  public listFocusObjects(): string[] {
    return Array.from(this.focusObjects.keys());
  }

  public async loadRoomGlb(
    url: string,
    loaderFactory: AssetLoaderFactory,
    parent: THREE.Scene
  ): Promise<THREE.Group> {
    this.dispose(parent);
    const gltf = await loaderFactory.loadGltf(url);
    const group = gltf.scene;
    group.name = "environment_room";
    group.traverse((obj) => {
      if ((obj as THREE.Mesh).isMesh) {
        obj.receiveShadow = true;
      }
      if (obj.name && obj.name.startsWith("focus_")) {
        const worldPos = new THREE.Vector3();
        obj.getWorldPosition(worldPos);
        this.registerFocusObject(obj.name, worldPos);
      }
    });
    parent.add(group);
    this.roomGroup = group;
    this.disposeFn = (root) => loaderFactory.disposeScene(root);
    return group;
  }

  public dispose(parent?: THREE.Scene): void {
    if (this.roomGroup) {
      if (parent) {
        parent.remove(this.roomGroup);
      }
      this.disposeFn?.(this.roomGroup);
      this.roomGroup = null;
    }
  }
}
