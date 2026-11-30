import * as THREE from "three";

const ARKIT_52_BLENDSHAPES = [
  "browDownLeft", "browDownRight", "browInnerUp", "browOuterUpLeft", "browOuterUpRight",
  "cheekPuff", "cheekSquintLeft", "cheekSquintRight",
  "eyeBlinkLeft", "eyeBlinkRight", "eyeLookDownLeft", "eyeLookDownRight",
  "eyeLookInLeft", "eyeLookInRight", "eyeLookOutLeft", "eyeLookOutRight",
  "eyeLookUpLeft", "eyeLookUpRight", "eyeSquintLeft", "eyeSquintRight",
  "eyeWideLeft", "eyeWideRight",
  "jawForward", "jawLeft", "jawOpen", "jawRight",
  "mouthClose", "mouthDimpleLeft", "mouthDimpleRight", "mouthFrownLeft", "mouthFrownRight",
  "mouthFunnel", "mouthLeft", "mouthLowerDownLeft", "mouthLowerDownRight",
  "mouthPressLeft", "mouthPressRight", "mouthPucker", "mouthRight",
  "mouthRollLower", "mouthRollUpper", "mouthShrugLower", "mouthShrugUpper",
  "mouthSmileLeft", "mouthSmileRight", "mouthStretchLeft", "mouthStretchRight",
  "mouthUpperUpLeft", "mouthUpperUpRight",
  "noseSneerLeft", "noseSneerRight", "tongueOut",
] as const;

const canvas = document.getElementById("canvas") as HTMLCanvasElement;
const hud = document.getElementById("hud") as HTMLDivElement;

const renderer = new THREE.WebGLRenderer({ canvas, antialias: true });
renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
renderer.setSize(window.innerWidth, window.innerHeight);

const scene = new THREE.Scene();
scene.background = new THREE.Color("#0b1120");
const camera = new THREE.PerspectiveCamera(45, window.innerWidth / window.innerHeight, 0.1, 100);
camera.position.set(0, 0.2, 2.8);

scene.add(new THREE.AmbientLight(0xffffff, 0.7));
const keyLight = new THREE.DirectionalLight(0xffffff, 1.3);
keyLight.position.set(2, 3, 4);
scene.add(keyLight);

// Reference head proxy driven by ARKit blendshape weights
const head = new THREE.Mesh(
  new THREE.IcosahedronGeometry(0.65, 2),
  new THREE.MeshStandardMaterial({ color: 0x60a5fa, roughness: 0.3, metalness: 0.2 })
);
scene.add(head);

const blendshapes: Record<string, number> = Object.fromEntries(
  ARKIT_52_BLENDSHAPES.map((name) => [name, 0])
);

let frames = 0;
let lastReport = performance.now();
let fps = 0;

function animate(now: number) {
  requestAnimationFrame(animate);
  const t = now * 0.001;

  blendshapes.jawOpen = (Math.sin(t * 3.0) + 1) * 0.35;
  blendshapes.mouthSmileLeft = (Math.sin(t * 1.5) + 1) * 0.25;
  blendshapes.mouthFunnel = (Math.cos(t * 2.2) + 1) * 0.15;
  blendshapes.eyeBlinkLeft = Math.sin(t * 0.8) > 0.96 ? 1 : 0;

  head.rotation.y = Math.sin(t * 0.6) * 0.35;
  head.scale.y = 1.0 + blendshapes.jawOpen * 0.08;

  renderer.render(scene, camera);
  frames++;

  if (now - lastReport >= 500) {
    fps = Math.round((frames * 1000) / (now - lastReport));
    frames = 0;
    lastReport = now;
    const memMb = (performance as unknown as { memory?: { usedJSHeapSize: number } }).memory
      ? Math.round(
          ((performance as unknown as { memory: { usedJSHeapSize: number } }).memory
            .usedJSHeapSize /
            1024 /
            1024) *
            10
        ) / 10
      : "N/A";
    hud.innerHTML = `
      <strong>3DGS / ARKit-52 Render Check</strong><br/>
      FPS: ${fps} | JS Heap: ${memMb} MB<br/>
      jawOpen: ${blendshapes.jawOpen.toFixed(2)} | mouthSmileLeft: ${blendshapes.mouthSmileLeft.toFixed(2)}<br/>
      mouthFunnel: ${blendshapes.mouthFunnel.toFixed(2)} | eyeBlinkLeft: ${blendshapes.eyeBlinkLeft.toFixed(2)}
    `;
  }
}

requestAnimationFrame(animate);
