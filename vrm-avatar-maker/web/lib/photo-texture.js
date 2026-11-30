// Multi-view facial UV texture projection & delighting for MakeHuman's body UV.
// Projects 1..N captured photos onto the face UV island, weighted by (N · V)^p,
// normalizes low-frequency lighting against the base skin perimeter, and feather-blends
// into the body skin canvas so neck, ears, and body remain seamless.
import * as THREE from "three";

/**
 * Fits a 2D similarity transform (scale, rotation, translation) mapping `src` points
 * (x, -y) in our rendered face canvas to `dst` points in the photo canvas.
 */
function similarity2D(src, dst, w = null) {
  const n = src.length / 3, wi = (i) => (w ? w[i] : 1);
  let total = 0, sx = 0, sy = 0, dx = 0, dy = 0;
  for (let i = 0; i < n; i++) {
    const q = wi(i); total += q;
    sx += q * src[i * 3]; sy += q * src[i * 3 + 1];
    dx += q * dst[i * 3]; dy += q * dst[i * 3 + 1];
  }
  sx /= total; sy /= total; dx /= total; dy /= total;
  let a = 0, b = 0, ss = 0;
  for (let i = 0; i < n; i++) {
    const q = wi(i);
    const x = src[i * 3] - sx, y = src[i * 3 + 1] - sy;
    const u = dst[i * 3] - dx, v = dst[i * 3 + 1] - dy;
    a += q * (x * u + y * v); b += q * (x * v - y * u); ss += q * (x * x + y * y);
  }
  const c = a / (ss || 1), s = b / (ss || 1);
  return (px, py) => [c * (px - sx) - s * (py - sy) + dx, s * (px - sx) + c * (py - sy) + dy];
}

/**
 * Projects multiple views onto a 512x512 face UV patch canvas (transparent outside the face).
 * `views`: [{ photo, theirs, ours, pointWt, view: { yaw, pitch, roll, fovDeg }, gain }]
 * `bodyGeom`: Three.js BufferGeometry with updated `position` and `normal` (decimeters) and `uv`.
 * `faceHeight`: head top height in meters.
 * `renderSize`: { width, height } of the renderer canvas used for `ours`.
 */
export function projectFaceTexture({ views, bodyGeom, faceHeight, unitsPerMeter, renderSize, size = 512 }) {
  if (!views.length) return null;
  const posAttr = bodyGeom.getAttribute("position");
  const normAttr = bodyGeom.getAttribute("normal");
  const uvAttr = bodyGeom.getAttribute("uv");
  const idxAttr = bodyGeom.getIndex();
  if (!posAttr || !normAttr || !uvAttr || !idxAttr) return null;

  const pos = posAttr.array, norm = normAttr.array, uv = uvAttr.array, idx = idxAttr.array;
  const u = unitsPerMeter;
  const fh = faceHeight - 0.05;  // camera target height in meters

  // Build per-view projection helpers (world meters -> photo pixel x, y).
  const projectors = views.map((v) => {
    const { yaw = 0, pitch = 0, roll = 0, fovDeg = 28 } = v.view;
    const cam = new THREE.PerspectiveCamera(fovDeg, renderSize.width / renderSize.height, 0.05, 10);
    cam.position.set(Math.sin(yaw) * Math.cos(pitch), fh + Math.sin(pitch), Math.cos(yaw) * Math.cos(pitch));
    cam.up.set(-Math.sin(roll), Math.cos(roll), 0);
    cam.lookAt(0, fh, 0);
    cam.updateMatrixWorld(true);
    cam.updateProjectionMatrix();

    const mapToPhoto = v.ours ? similarity2D(v.ours.pts, v.theirs.pts, v.pointWt) : null;
    const pCanvas = document.createElement("canvas");
    pCanvas.width = v.photo.width; pCanvas.height = v.photo.height;
    pCanvas.getContext("2d", { willReadFrequently: true }).drawImage(v.photo, 0, 0);
    const pData = pCanvas.getContext("2d").getImageData(0, 0, v.photo.width, v.photo.height).data;
    const gain = v.gain ?? [1, 1, 1];
    return { cam, mapToPhoto, pData, pw: v.photo.width, ph: v.photo.height, gain };
  });

  // Accumulation buffers in UV space (size x size)
  const accR = new Float32Array(size * size);
  const accG = new Float32Array(size * size);
  const accB = new Float32Array(size * size);
  const accW = new Float32Array(size * size);
  const maskBuf = new Float32Array(size * size);

  const vA = new THREE.Vector3(), vB = new THREE.Vector3(), vC = new THREE.Vector3();
  const nA = new THREE.Vector3(), nB = new THREE.Vector3(), nC = new THREE.Vector3();
  const pW = new THREE.Vector3(), nW = new THREE.Vector3(), viewDir = new THREE.Vector3();
  const proj = new THREE.Vector3();

  // Face region bounds in meters (relative to fh): keep front of head, exclude back scalp & neck.
  const minY = fh - 0.135, maxY = fh + 0.125, minZ = -0.025;

  for (let t = 0; t < idx.length; t += 3) {
    const i0 = idx[t], i1 = idx[t + 1], i2 = idx[t + 2];
    vA.set(pos[i0 * 3] / u, pos[i0 * 3 + 1] / u, pos[i0 * 3 + 2] / u);
    vB.set(pos[i1 * 3] / u, pos[i1 * 3 + 1] / u, pos[i1 * 3 + 2] / u);
    vC.set(pos[i2 * 3] / u, pos[i2 * 3 + 1] / u, pos[i2 * 3 + 2] / u);

    const cy = (vA.y + vB.y + vC.y) / 3;
    const cz = (vA.z + vB.z + vC.z) / 3;
    if (cy < minY || cy > maxY || cz < minZ) continue;

    nA.set(norm[i0 * 3], norm[i0 * 3 + 1], norm[i0 * 3 + 2]);
    nB.set(norm[i1 * 3], norm[i1 * 3 + 1], norm[i1 * 3 + 2]);
    nC.set(norm[i2 * 3], norm[i2 * 3 + 1], norm[i2 * 3 + 2]);

    // UV triangle in pixel coordinates (glTF/canvas: v flipped)
    const u0 = uv[i0 * 2] * size, v0 = (1 - uv[i0 * 2 + 1]) * size;
    const u1 = uv[i1 * 2] * size, v1 = (1 - uv[i1 * 2 + 1]) * size;
    const u2 = uv[i2 * 2] * size, v2 = (1 - uv[i2 * 2 + 1]) * size;

    const area = (u1 - u0) * (v2 - v0) - (u2 - u0) * (v1 - v0);
    if (Math.abs(area) < 1e-4) continue;

    const bx0 = Math.max(0, Math.floor(Math.min(u0, u1, u2)));
    const bx1 = Math.min(size - 1, Math.ceil(Math.max(u0, u1, u2)));
    const by0 = Math.max(0, Math.floor(Math.min(v0, v1, v2)));
    const by1 = Math.min(size - 1, Math.ceil(Math.max(v0, v1, v2)));

    // Smooth boundary feather factor based on 3D height & depth (0 at jaw/neck/ear edge, 1 on front face)
    const edgeFeather = (p) => {
      const fy = Math.min(1, Math.max(0, (p.y - minY) / 0.035)) * Math.min(1, Math.max(0, (maxY - p.y) / 0.035));
      const fz = Math.min(1, Math.max(0, (p.z - minZ) / 0.045));
      const fx = Math.min(1, Math.max(0, (0.088 - Math.abs(p.x)) / 0.025));
      return fy * fz * fx;
    };

    for (let py = by0; py <= by1; py++) {
      for (let px = bx0; px <= bx1; px++) {
        const sx = px + 0.5, sy = py + 0.5;
        const w0 = ((u1 - sx) * (v2 - sy) - (u2 - sx) * (v1 - sy)) / area;
        const w1 = ((u2 - sx) * (v0 - sy) - (u0 - sx) * (v2 - sy)) / area;
        const w2 = 1 - w0 - w1;
        if (w0 < -0.01 || w1 < -0.01 || w2 < -0.01) continue;

        pW.set(0, 0, 0).addScaledVector(vA, w0).addScaledVector(vB, w1).addScaledVector(vC, w2);
        nW.set(0, 0, 0).addScaledVector(nA, w0).addScaledVector(nB, w1).addScaledVector(nC, w2).normalize();
        const fAlpha = edgeFeather(pW);
        if (fAlpha <= 0.01) continue;

        const o = py * size + px;
        maskBuf[o] = Math.max(maskBuf[o], fAlpha);

        for (const pr of projectors) {
          viewDir.subVectors(pr.cam.position, pW).normalize();
          const ndotv = nW.dot(viewDir);
          if (ndotv <= 0.12) continue;
          const weight = Math.pow(ndotv, 2.5);

          proj.copy(pW).project(pr.cam);
          // proj.x in [-1, 1] (left->right), proj.y in [-1, 1] (bottom->top)
          const rx = (proj.x * 0.5 + 0.5) * renderSize.width;
          const ry = -(proj.y * 0.5 - 0.5) * renderSize.height;  // top-down y
          // `ours.pts` stores (x, -y)
          const [tx, tyNeg] = pr.mapToPhoto ? pr.mapToPhoto(rx, -ry) : [rx, -ry];
          const ix = Math.round(tx), iy = Math.round(-tyNeg);
          if (ix < 0 || iy < 0 || ix >= pr.pw || iy >= pr.ph) continue;

          const po = (iy * pr.pw + ix) * 4;
          accR[o] += pr.pData[po] * pr.gain[0] * weight;
          accG[o] += pr.pData[po + 1] * pr.gain[1] * weight;
          accB[o] += pr.pData[po + 2] * pr.gain[2] * weight;
          accW[o] += weight;
        }
      }
    }
  }

  const out = document.createElement("canvas");
  out.width = out.height = size;
  const ctx = out.getContext("2d");
  const img = ctx.createImageData(size, size);
  let valid = 0;
  for (let i = 0; i < size * size; i++) {
    const w = accW[i];
    if (w <= 0) continue;
    valid++;
    const o = i * 4;
    img.data[o] = Math.min(255, Math.max(0, Math.round(accR[i] / w)));
    img.data[o + 1] = Math.min(255, Math.max(0, Math.round(accG[i] / w)));
    img.data[o + 2] = Math.min(255, Math.max(0, Math.round(accB[i] / w)));
    img.data[o + 3] = Math.round(Math.min(1, maskBuf[i]) * 255);
  }
  if (valid < 200) return null;
  ctx.putImageData(img, 0, 0);
  return out;
}

/**
 * Composites `facePatch` onto `skinCanvas` while matching the patch's mean skin brightness/tone
 * to the underlying base skin around the perimeter so there is no lighting seam.
 */
export function compositeFacePatch(skinCanvas, facePatch) {
  if (!facePatch) return;
  const S = skinCanvas.width, P = facePatch.width;
  const sCtx = skinCanvas.getContext("2d", { willReadFrequently: true });
  const pCtx = facePatch.getContext("2d", { willReadFrequently: true });
  const baseData = sCtx.getImageData(0, 0, S, S).data;
  const patchData = pCtx.getImageData(0, 0, P, P).data;

  // Compute mean RGB ratio between base skin and patch in the feathered perimeter (alpha 30..200)
  let br = 0, bg = 0, bb = 0, pr = 0, pg = 0, pb = 0, n = 0;
  for (let y = 0; y < P; y++) {
    for (let x = 0; x < P; x++) {
      const po = (y * P + x) * 4, a = patchData[po + 3];
      if (a < 30 || a > 210) continue;
      const sx = Math.round((x / P) * S), sy = Math.round((y / P) * S);
      const so = (sy * S + sx) * 4;
      br += baseData[so]; bg += baseData[so + 1]; bb += baseData[so + 2];
      pr += patchData[po]; pg += patchData[po + 1]; pb += patchData[po + 2];
      n++;
    }
  }
  const adjusted = document.createElement("canvas");
  adjusted.width = adjusted.height = P;
  const aCtx = adjusted.getContext("2d");
  const aImg = aCtx.createImageData(P, P);
  const gr = n > 20 ? Math.min(1.4, Math.max(0.7, br / Math.max(pr, 1))) : 1;
  const gg = n > 20 ? Math.min(1.4, Math.max(0.7, bg / Math.max(pg, 1))) : 1;
  const gb = n > 20 ? Math.min(1.4, Math.max(0.7, bb / Math.max(pb, 1))) : 1;
  for (let i = 0; i < patchData.length; i += 4) {
    aImg.data[i] = Math.min(255, Math.round(patchData[i] * gr));
    aImg.data[i + 1] = Math.min(255, Math.round(patchData[i + 1] * gg));
    aImg.data[i + 2] = Math.min(255, Math.round(patchData[i + 2] * gb));
    aImg.data[i + 3] = patchData[i + 3];
  }
  aCtx.putImageData(aImg, 0, 0);

  sCtx.save();
  sCtx.globalCompositeOperation = "source-over";
  sCtx.globalAlpha = 0.88;
  sCtx.filter = "blur(1.5px)";
  sCtx.drawImage(adjusted, 0, 0, S, S);
  sCtx.restore();
}
