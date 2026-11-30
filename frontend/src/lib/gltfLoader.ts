import * as THREE from "three";
import { DRACOLoader } from "three/examples/jsm/loaders/DRACOLoader.js";
import { GLTFLoader, type GLTF } from "three/examples/jsm/loaders/GLTFLoader.js";
import { KTX2Loader } from "three/examples/jsm/loaders/KTX2Loader.js";
import { MeshoptDecoder } from "three/examples/jsm/libs/meshopt_decoder.module.js";
import { VRM, VRMLoaderPlugin, VRMUtils } from "@pixiv/three-vrm";
import { VRMAnimation, VRMAnimationLoaderPlugin } from "@pixiv/three-vrm-animation";

export class AssetLoaderFactory {
  private static instance: AssetLoaderFactory | null = null;

  private readonly dracoLoader: DRACOLoader;
  private readonly ktx2Loader: KTX2Loader;
  private readonly gltfLoader: GLTFLoader;
  private readonly vrmLoader: GLTFLoader;

  private constructor(gl: THREE.WebGLRenderer) {
    this.dracoLoader = new DRACOLoader();
    this.dracoLoader.setDecoderPath("/decoders/draco/");

    this.ktx2Loader = new KTX2Loader();
    this.ktx2Loader.setTranscoderPath("/decoders/basis/");
    this.ktx2Loader.detectSupport(gl);

    this.gltfLoader = new GLTFLoader();
    this.gltfLoader.setDRACOLoader(this.dracoLoader);
    this.gltfLoader.setKTX2Loader(this.ktx2Loader);
    this.gltfLoader.setMeshoptDecoder(MeshoptDecoder);

    this.vrmLoader = new GLTFLoader();
    this.vrmLoader.setDRACOLoader(this.dracoLoader);
    this.vrmLoader.setKTX2Loader(this.ktx2Loader);
    this.vrmLoader.setMeshoptDecoder(MeshoptDecoder);
    this.vrmLoader.register((parser) => new VRMLoaderPlugin(parser));
    this.vrmLoader.register((parser) => new VRMAnimationLoaderPlugin(parser));
  }

  public static getInstance(gl: THREE.WebGLRenderer): AssetLoaderFactory {
    if (!AssetLoaderFactory.instance) {
      AssetLoaderFactory.instance = new AssetLoaderFactory(gl);
    }
    return AssetLoaderFactory.instance;
  }

  public async loadGltf(url: string): Promise<GLTF> {
    return this.gltfLoader.loadAsync(url);
  }

  public async loadVrm(url: string): Promise<VRM> {
    const gltf = await this.vrmLoader.loadAsync(url);
    const vrm = gltf.userData.vrm as VRM | undefined;
    if (!vrm) {
      throw new Error(`Loaded asset at ${url} does not contain a valid VRM`);
    }
    VRMUtils.removeUnnecessaryVertices(gltf.scene);
    VRMUtils.combineSkeletons(gltf.scene);
    VRMUtils.rotateVRM0(vrm);
    vrm.scene.traverse((obj) => {
      if ((obj as THREE.Mesh).isMesh) {
        obj.castShadow = true;
        obj.receiveShadow = true;
      }
    });
    return vrm;
  }

  public async loadVrma(url: string): Promise<VRMAnimation[]> {
    const gltf = await this.vrmLoader.loadAsync(url);
    return (gltf.userData.vrmAnimations as VRMAnimation[] | undefined) ?? [];
  }

  public disposeScene(root: THREE.Object3D): void {
    VRMUtils.deepDispose(root);
  }
}
