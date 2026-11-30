// Procedural PBR micro-detail maps and studio HDRI environment for AAA-style real-time rendering.
// Generated on demand in the browser with zero external network requests.
import * as THREE from "three";

// Deterministic fast hash for repeatable pore/weave/strand micro-noise.
function hash2(x, y) {
  let n = Math.imul(x, 374761393) + Math.imul(y, 668265263);
  n = (n ^ (n >>> 13)) * 1274126177;
  return ((n ^ (n >>> 16)) >>> 0) / 4294967296;
}

function smoothNoise(x, y, period) {
  const xi = Math.floor(x), yi = Math.floor(y);
  const xf = x - xi, yf = y - yi;
  const u = xf * xf * (3 - 2 * xf), v = yf * yf * (3 - 2 * yf);
  const x0 = ((xi % period) + period) % period, x1 = (x0 + 1) % period;
  const y0 = ((yi % period) + period) % period, y1 = (y0 + 1) % period;
  const a = hash2(x0, y0), b = hash2(x1, y0), c = hash2(x0, y1), d = hash2(x1, y1);
  return (a * (1 - u) + b * u) * (1 - v) + (c * (1 - u) + d * u) * v;
}

function heightToNormal(height, size, strength) {
  const data = new Uint8Array(size * size * 4);
  const at = (x, y) => height[((y + size) % size) * size + ((x + size) % size)];
  for (let y = 0; y < size; y++) {
    for (let x = 0; x < size; x++) {
      const dx = (at(x + 1, y) - at(x - 1, y)) * strength;
      const dy = (at(x, y + 1) - at(x, y - 1)) * strength;
      const nx = -dx, ny = -dy, nz = 1;
      const len = Math.hypot(nx, ny, nz) || 1;
      const o = (y * size + x) * 4;
      data[o] = Math.round((nx / len * 0.5 + 0.5) * 255);
      data[o + 1] = Math.round((ny / len * 0.5 + 0.5) * 255);
      data[o + 2] = Math.round((nz / len * 0.5 + 0.5) * 255);
      data[o + 3] = 255;
    }
  }
  const tex = new THREE.DataTexture(data, size, size, THREE.RGBAFormat);
  tex.wrapS = tex.wrapT = THREE.RepeatWrapping;
  tex.needsUpdate = true;
  return tex;
}

function makeRepeatCanvasTexture(canvas) {
  const tex = new THREE.CanvasTexture(canvas);
  tex.wrapS = tex.wrapT = THREE.RepeatWrapping;
  tex.needsUpdate = true;
  return tex;
}

/** Procedural studio HDR-like environment map via PMREMGenerator (soft overhead key, warm/cool fill, rim). */
export function createStudioEnv(renderer) {
  const pmrem = new THREE.PMREMGenerator(renderer);
  pmrem.compileEquirectangularShader();
  const envScene = new THREE.Scene();
  envScene.background = new THREE.Color(0x282b30);

  const addPanel = (color, intensity, pos, scale) => {
    const mat = new THREE.MeshBasicMaterial({ color: new THREE.Color(color).multiplyScalar(intensity), side: THREE.DoubleSide });
    const mesh = new THREE.Mesh(new THREE.PlaneGeometry(1, 1), mat);
    mesh.position.set(...pos);
    mesh.scale.set(...scale);
    mesh.lookAt(0, 0, 0);
    envScene.add(mesh);
  };
  // Soft warm key upper-right, cool fill left, crisp rim behind, subtle ground bounce.
  addPanel(0xfff5e8, 4.2, [4, 5, 4], [5, 5, 1]);
  addPanel(0xdce8ff, 2.0, [-5, 2, 3], [6, 5, 1]);
  addPanel(0xffffff, 3.0, [0, 4, -5], [6, 3, 1]);
  addPanel(0x4a433d, 0.9, [0, -5, 0], [10, 10, 1]);

  const rt = pmrem.fromScene(envScene, 0.04);
  pmrem.dispose();
  return rt.texture;
}

let cachedSkin = null;
/** Tileable pore-level normal map + roughness map (green channel = roughness in glTF). */
export function skinDetailMaps(size = 256) {
  if (cachedSkin) return cachedSkin;
  const h = new Float32Array(size * size);
  const rCanvas = document.createElement("canvas");
  rCanvas.width = rCanvas.height = size;
  const rCtx = rCanvas.getContext("2d");
  const rImg = rCtx.createImageData(size, size);

  for (let y = 0; y < size; y++) {
    for (let x = 0; x < size; x++) {
      // Multi-octave fine skin pores + micro-creases
      const n1 = smoothNoise(x * 0.25, y * 0.25, size >> 2);
      const n2 = smoothNoise(x * 0.5, y * 0.5, size >> 1);
      const pore = Math.pow(hash2(x, y), 6) * -0.45;
      const val = n1 * 0.5 + n2 * 0.35 + pore;
      h[y * size + x] = val;
      // Roughness between ~0.46 (pores/oily micro-peaks) and ~0.64 (matte skin)
      const rough = Math.round((0.50 + 0.14 * n1 - 0.06 * n2) * 255);
      const o = (y * size + x) * 4;
      rImg.data[o] = 255;
      rImg.data[o + 1] = rough;
      rImg.data[o + 2] = 0;
      rImg.data[o + 3] = 255;
    }
  }
  rCtx.putImageData(rImg, 0, 0);
  const normalMap = heightToNormal(h, size, 1.4);
  normalMap.repeat.set(8, 8);
  const roughnessMap = makeRepeatCanvasTexture(rCanvas);
  roughnessMap.repeat.set(8, 8);
  cachedSkin = { normalMap, roughnessMap, roughnessCanvas: rCanvas };
  return cachedSkin;
}

let cachedHair = null;
/** Directional strand normal + roughness maps for hair cards. */
export function hairDetailMaps(size = 256) {
  if (cachedHair) return cachedHair;
  const h = new Float32Array(size * size);
  const rCanvas = document.createElement("canvas");
  rCanvas.width = rCanvas.height = size;
  const rCtx = rCanvas.getContext("2d");
  const rImg = rCtx.createImageData(size, size);

  for (let y = 0; y < size; y++) {
    for (let x = 0; x < size; x++) {
      // Vertical strand grooves (high frequency in X, low frequency in Y)
      const strand = smoothNoise(x * 0.75, y * 0.04, Math.max(4, Math.round(size * 0.75)));
      const fine = smoothNoise(x * 1.5, y * 0.08, Math.max(8, Math.round(size * 1.5)));
      h[y * size + x] = strand * 0.65 + fine * 0.35;
      const rough = Math.round((0.32 + 0.22 * strand) * 255);
      const o = (y * size + x) * 4;
      rImg.data[o] = 255;
      rImg.data[o + 1] = rough;
      rImg.data[o + 2] = 0;
      rImg.data[o + 3] = 255;
    }
  }
  rCtx.putImageData(rImg, 0, 0);
  const normalMap = heightToNormal(h, size, 2.2);
  normalMap.repeat.set(4, 2);
  const roughnessMap = makeRepeatCanvasTexture(rCanvas);
  roughnessMap.repeat.set(4, 2);
  cachedHair = { normalMap, roughnessMap };
  return cachedHair;
}

let cachedCloth = null;
/** Subtle fabric weave normal + roughness maps for garments. */
export function clothDetailMaps(size = 128) {
  if (cachedCloth) return cachedCloth;
  const h = new Float32Array(size * size);
  const rCanvas = document.createElement("canvas");
  rCanvas.width = rCanvas.height = size;
  const rCtx = rCanvas.getContext("2d");
  const rImg = rCtx.createImageData(size, size);

  for (let y = 0; y < size; y++) {
    for (let x = 0; x < size; x++) {
      const warp = Math.sin(x * Math.PI * 0.5) * 0.5 + 0.5;
      const weft = Math.sin(y * Math.PI * 0.5) * 0.5 + 0.5;
      const weave = ((x + y) & 1) ? warp : weft;
      h[y * size + x] = weave * 0.7 + smoothNoise(x * 0.2, y * 0.2, size) * 0.3;
      const rough = Math.round((0.72 + 0.14 * weave) * 255);
      const o = (y * size + x) * 4;
      rImg.data[o] = 255;
      rImg.data[o + 1] = rough;
      rImg.data[o + 2] = 0;
      rImg.data[o + 3] = 255;
    }
  }
  rCtx.putImageData(rImg, 0, 0);
  const normalMap = heightToNormal(h, size, 1.1);
  normalMap.repeat.set(16, 16);
  const roughnessMap = makeRepeatCanvasTexture(rCanvas);
  roughnessMap.repeat.set(16, 16);
  cachedCloth = { normalMap, roughnessMap };
  return cachedCloth;
}
