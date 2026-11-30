"""Commercial-safe Photo -> UV Albedo & Facial Proportion Deltas (MediaPipe Apache-2.0)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from worker.avatar.liveportrait.mediapipe_cropper import _extract_mediapipe_landmarks

# MediaPipe 478-landmark indices (Apache-2.0)
_LEFT_EYE_CENTER_IDX = (33, 133)
_RIGHT_EYE_CENTER_IDX = (362, 263)
_NOSE_BRIDGE_IDX = 6
_NOSE_TIP_IDX = 1
_JAW_LEFT_IDX = 234
_JAW_RIGHT_IDX = 454
_BROW_LEFT_IDX = 105
_BROW_RIGHT_IDX = 334
_FOREHEAD_TOP_IDX = 10
_CHIN_BOTTOM_IDX = 152

# Face oval indices for skin-tone sampling and alpha-feathered UV projection
_FACE_OVAL_INDICES = (
    10, 338, 297, 332, 284, 251, 389, 356, 454, 323, 361, 288,
    397, 365, 379, 378, 400, 377, 152, 148, 176, 149, 150, 136,
    172, 58, 132, 93, 234, 127, 162, 21, 54, 103, 67, 109,
)


@dataclass(frozen=True)
class PhotoToUvResult:
    """Outputs of photo-to-UV projection and facial proportion fitting."""

    albedo_path: Path
    deltas_path: Path
    deltas: dict[str, float]
    landmarks_detected: bool


class PhotoToUvProjector:
    """Projects a validated portrait onto a 1024x1024 UV albedo atlas and extracts facial deltas."""

    def __init__(self, atlas_size: int = 1024) -> None:
        self._atlas_size = atlas_size

    def process(self, bgr_image: np.ndarray, out_dir: Path) -> PhotoToUvResult:
        out_dir.mkdir(parents=True, exist_ok=True)
        h, w = bgr_image.shape[:2]
        rgb = cv2.cvtColor(bgr_image, cv2.COLOR_BGR2RGB)
        lms = _extract_mediapipe_landmarks(rgb)

        if lms is not None and len(lms) >= 468:
            def pt(idx: int) -> np.ndarray:
                return np.array([lms[idx].x * w, lms[idx].y * h], dtype=np.float32)

            left_eye = 0.5 * (pt(_LEFT_EYE_CENTER_IDX[0]) + pt(_LEFT_EYE_CENTER_IDX[1]))
            right_eye = 0.5 * (pt(_RIGHT_EYE_CENTER_IDX[0]) + pt(_RIGHT_EYE_CENTER_IDX[1]))
            jaw_left = pt(_JAW_LEFT_IDX)
            jaw_right = pt(_JAW_RIGHT_IDX)
            nose_bridge = pt(_NOSE_BRIDGE_IDX)
            nose_tip = pt(_NOSE_TIP_IDX)
            brow_mid = 0.5 * (pt(_BROW_LEFT_IDX) + pt(_BROW_RIGHT_IDX))
            forehead = pt(_FOREHEAD_TOP_IDX)
            chin = pt(_CHIN_BOTTOM_IDX)
            oval_pts = np.array([pt(i) for i in _FACE_OVAL_INDICES], dtype=np.float32)
            landmarks_detected = True
        else:
            # Deterministic centered fallback for synthetic/unit-test images without full facial texture
            cx, cy = w * 0.5, h * 0.48
            span = min(w, h) * 0.24
            left_eye = np.array([cx - span * 0.45, cy - span * 0.30], dtype=np.float32)
            right_eye = np.array([cx + span * 0.45, cy - span * 0.30], dtype=np.float32)
            jaw_left = np.array([cx - span * 0.85, cy + span * 0.15], dtype=np.float32)
            jaw_right = np.array([cx + span * 0.85, cy + span * 0.15], dtype=np.float32)
            nose_bridge = np.array([cx, cy - span * 0.25], dtype=np.float32)
            nose_tip = np.array([cx, cy + span * 0.18], dtype=np.float32)
            brow_mid = np.array([cx, cy - span * 0.48], dtype=np.float32)
            forehead = np.array([cx, cy - span * 0.85], dtype=np.float32)
            chin = np.array([cx, cy + span * 0.92], dtype=np.float32)
            angles = np.linspace(0, 2 * np.pi, len(_FACE_OVAL_INDICES), endpoint=False)
            oval_pts = np.stack(
                [cx + np.cos(angles) * span * 0.85, cy + np.sin(angles) * span * 0.95],
                axis=1,
            ).astype(np.float32)
            landmarks_detected = False

        face_height = max(float(np.linalg.norm(chin - forehead)), 1.0)
        jaw_width_ratio = float(np.linalg.norm(jaw_right - jaw_left)) / face_height
        eye_spacing_ratio = float(np.linalg.norm(right_eye - left_eye)) / face_height
        nose_length_ratio = float(np.linalg.norm(nose_tip - nose_bridge)) / face_height
        brow_height_ratio = float(np.linalg.norm(0.5 * (left_eye + right_eye) - brow_mid)) / face_height

        # Normalized deltas around canonical human averages (clamped to safe anatomical bounds)
        deltas = {
            "jaw_width": float(np.clip((jaw_width_ratio - 0.72) * 0.5, -0.15, 0.15)),
            "eye_spacing": float(np.clip((eye_spacing_ratio - 0.36) * 0.5, -0.12, 0.12)),
            "nose_length": float(np.clip((nose_length_ratio - 0.22) * 0.5, -0.10, 0.10)),
            "brow_height": float(np.clip((brow_height_ratio - 0.11) * 0.5, -0.10, 0.10)),
        }

        albedo_bgr = self._project_uv_atlas(bgr_image, oval_pts, left_eye, right_eye, chin, forehead)

        albedo_path = out_dir / "albedo.png"
        deltas_path = out_dir / "deltas.json"
        cv2.imwrite(str(albedo_path), albedo_bgr)
        deltas_path.write_text(json.dumps(deltas, indent=2), encoding="utf-8")

        return PhotoToUvResult(
            albedo_path=albedo_path,
            deltas_path=deltas_path,
            deltas=deltas,
            landmarks_detected=landmarks_detected,
        )

    def _project_uv_atlas(
        self,
        bgr_image: np.ndarray,
        oval_pts: np.ndarray,
        left_eye: np.ndarray,
        right_eye: np.ndarray,
        chin: np.ndarray,
        forehead: np.ndarray,
    ) -> np.ndarray:
        size = self._atlas_size
        h, w = bgr_image.shape[:2]

        # Sample median skin tone inside the face oval
        mask_src = np.zeros((h, w), dtype=np.uint8)
        cv2.fillPoly(mask_src, [np.round(oval_pts).astype(np.int32)], 255)
        skin_pixels = bgr_image[mask_src > 0]
        if len(skin_pixels) > 0:
            median_skin = np.median(skin_pixels, axis=0).astype(np.uint8)
        else:
            median_skin = np.array([150, 175, 210], dtype=np.uint8)

        # Base atlas filled with uniform skin tone so back/sides of head have seamless color
        atlas = np.full((size, size, 3), median_skin, dtype=np.uint8)

        # Align face into the central UV face region [0.22..0.78] x [0.18..0.82]
        eye_mid = 0.5 * (left_eye + right_eye)
        face_center = 0.5 * (forehead + chin)
        src_tri = np.array(
            [
                left_eye,
                right_eye,
                chin,
            ],
            dtype=np.float32,
        )
        dst_tri = np.array(
            [
                [size * 0.39, size * 0.42],
                [size * 0.61, size * 0.42],
                [size * 0.50, size * 0.74],
            ],
            dtype=np.float32,
        )
        # Ensure non-collinear triangle
        if abs(float(np.linalg.det(np.column_stack([src_tri, np.ones(3)])))) < 1e-3:
            cx, cy = float(face_center[0]), float(face_center[1])
            src_tri = np.array(
                [[cx - 40, cy - 20], [cx + 40, cy - 20], [cx, cy + 60]],
                dtype=np.float32,
            )
            _ = eye_mid

        affine = cv2.getAffineTransform(src_tri, dst_tri)
        warped_face = cv2.warpAffine(
            bgr_image,
            affine,
            (size, size),
            flags=cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_REPLICATE,
        )
        warped_mask = cv2.warpAffine(
            mask_src,
            affine,
            (size, size),
            flags=cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_CONSTANT,
            borderValue=0,
        )

        # Smoothly feather the mask edge to avoid any harsh seam against the median skin atlas
        blur_k = max(31, (size // 16) | 1)
        feathered = cv2.GaussianBlur(warped_mask.astype(np.float32) / 255.0, (blur_k, blur_k), 0)
        alpha = np.clip(feathered[..., None], 0.0, 1.0)

        blended = warped_face.astype(np.float32) * alpha + atlas.astype(np.float32) * (1.0 - alpha)
        return np.clip(blended, 0, 255).astype(np.uint8)
