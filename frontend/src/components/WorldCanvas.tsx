import { useEffect, useRef, useState } from "react";
import { Canvas, useFrame, useThree } from "@react-three/fiber";
import { ContactShadows, Grid, OrbitControls } from "@react-three/drei";
import type { Mesh } from "three";
import type { OrbitControls as OrbitControlsImpl } from "three-stdlib";

import type { AvatarController } from "../controllers/AvatarController";
import type { CameraController } from "../controllers/CameraController";
import type { EnvironmentManager } from "../controllers/EnvironmentManager";
import type { PerformanceManager, PerformancePreset } from "../controllers/PerformanceManager";
import type { SceneConfig } from "../controllers/SceneManager";
import { AssetLoaderFactory } from "../lib/gltfLoader";

function ReferenceAvatarMesh() {
  const meshRef = useRef<Mesh>(null);

  useFrame((_, delta) => {
    if (meshRef.current) {
      meshRef.current.rotation.y += delta * 0.55;
    }
  });

  return (
    <mesh ref={meshRef} position={[0, 1.05, 0]} castShadow>
      <icosahedronGeometry args={[0.65, 1]} />
      <meshStandardMaterial color="#60a5fa" roughness={0.28} metalness={0.35} />
    </mesh>
  );
}

interface AvatarStageProps {
  avatarUrl: string | null;
  avatarController: AvatarController;
  cameraController: CameraController;
  environmentManager: EnvironmentManager;
  performanceManager: PerformanceManager;
  onAvatarLoadError?: (message: string | null) => void;
}

function AvatarStage({
  avatarUrl,
  avatarController,
  cameraController,
  environmentManager,
  performanceManager,
  onAvatarLoadError,
}: AvatarStageProps) {
  const { gl, scene, camera } = useThree();
  const controlsRef = useRef<OrbitControlsImpl | null>(null);
  const [hasCustomAvatar, setHasCustomAvatar] = useState(false);

  useEffect(() => {
    avatarController.attachSceneContext(cameraController, environmentManager);
    environmentManager.registerFocusObject("photo_frame_1", [1.2, 1.3, -0.5]);
  }, [avatarController, cameraController, environmentManager]);

  useEffect(() => {
    let cancelled = false;
    if (!avatarUrl) {
      avatarController.disposeDriver();
      setHasCustomAvatar(false);
      onAvatarLoadError?.(null);
      return;
    }

    const loaderFactory = AssetLoaderFactory.getInstance(gl);
    void avatarController
      .loadAvatar(avatarUrl, scene, camera, loaderFactory)
      .then(() => {
        if (!cancelled) {
          setHasCustomAvatar(true);
          onAvatarLoadError?.(null);
        }
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setHasCustomAvatar(false);
          onAvatarLoadError?.(err instanceof Error ? err.message : "Failed to load avatar");
        }
      });

    return () => {
      cancelled = true;
    };
  }, [avatarUrl, avatarController, gl, scene, camera, onAvatarLoadError]);

  useEffect(() => {
    return () => {
      avatarController.disposeDriver();
      environmentManager.dispose(scene);
    };
  }, [avatarController, environmentManager, scene]);

  useFrame((_, delta) => {
    performanceManager.recordFrame(delta);
    avatarController.update(delta);
    cameraController.update(camera, controlsRef.current, delta);
  });

  return (
    <>
      {!hasCustomAvatar && <ReferenceAvatarMesh />}
      <OrbitControls
        ref={controlsRef}
        enableDamping
        target={[0, 0.95, 0]}
        maxPolarAngle={Math.PI / 2 - 0.05}
        onStart={() => cameraController.setUserDragging(true)}
        onEnd={() => cameraController.setUserDragging(false)}
      />
    </>
  );
}

interface WorldCanvasProps {
  preset: PerformancePreset;
  sceneConfig: SceneConfig;
  avatarUrl: string | null;
  avatarController: AvatarController;
  cameraController: CameraController;
  environmentManager: EnvironmentManager;
  performanceManager: PerformanceManager;
  onAvatarLoadError?: (message: string | null) => void;
}

export function WorldCanvas({
  preset,
  sceneConfig,
  avatarUrl,
  avatarController,
  cameraController,
  environmentManager,
  performanceManager,
  onAvatarLoadError,
}: WorldCanvasProps) {
  return (
    <Canvas
      shadows={preset.shadows && sceneConfig.shadowsEnabled}
      dpr={preset.dpr}
      gl={{ antialias: preset.antialias, powerPreference: "high-performance" }}
      camera={{ position: [0, 1.45, 3.6], fov: 45 }}
      style={{ width: "100%", height: "100%" }}
    >
      <color attach="background" args={[sceneConfig.backgroundColor]} />
      <fog attach="fog" args={[sceneConfig.fogColor, sceneConfig.fogNear, sceneConfig.fogFar]} />

      <ambientLight intensity={sceneConfig.ambientIntensity} />
      <directionalLight
        position={[3, 5, 4]}
        intensity={sceneConfig.keyLightIntensity}
        castShadow={preset.shadows}
      />
      <directionalLight
        position={[-3, 2, -2]}
        intensity={sceneConfig.fillLightIntensity}
        color="#93c5fd"
      />

      <AvatarStage
        avatarUrl={avatarUrl}
        avatarController={avatarController}
        cameraController={cameraController}
        environmentManager={environmentManager}
        performanceManager={performanceManager}
        onAvatarLoadError={onAvatarLoadError}
      />

      <Grid
        infiniteGrid
        cellSize={0.5}
        sectionSize={2.5}
        fadeDistance={18}
        cellColor="#1e293b"
        sectionColor="#334155"
      />
      {preset.shadows && (
        <ContactShadows position={[0, 0.01, 0]} opacity={0.45} scale={8} blur={2.2} />
      )}
    </Canvas>
  );
}
