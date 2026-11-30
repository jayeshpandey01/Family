import math
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Protocol

import cv2
import mediapipe as mp
import numpy as np


@dataclass(frozen=True)
class QualityGateResult:
    """Structured result from the MediaPipe face, landmark & lighting quality gate."""

    passed: bool
    face_count: int
    min_resolution_ok: bool
    lighting_score: float
    sharpness_score: float
    head_pose: dict[str, float] | None = None
    rejection_reasons: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class FaceQualityEvaluator(Protocol):
    """Interface for evaluating face/landmark/lighting quality on an image."""

    def evaluate_image(self, image_path: Path) -> QualityGateResult: ...


def _ensure_landmarker_model() -> Path:
    model_dir = Path("/tmp/paw_models")
    model_dir.mkdir(parents=True, exist_ok=True)
    model_path = model_dir / "face_landmarker.task"
    if not model_path.exists():
        url = (
            "https://storage.googleapis.com/mediapipe-models/"
            "face_landmarker/face_landmarker/float16/1/face_landmarker.task"
        )
        urllib.request.urlretrieve(url, model_path)
    return model_path


def _estimate_head_pose_from_landmarks(landmarks: list[Any]) -> dict[str, float]:
    """Estimate approximate yaw, pitch, roll (degrees) from MediaPipe 478 landmarks."""
    if len(landmarks) < 264:
        return {"yaw": 0.0, "pitch": 0.0, "roll": 0.0}
    nose = landmarks[1]
    left_eye = landmarks[33]
    right_eye = landmarks[263]
    chin = landmarks[152]

    eye_mid_x = (left_eye.x + right_eye.x) / 2.0
    eye_mid_y = (left_eye.y + right_eye.y) / 2.0
    eye_dist = max(math.hypot(right_eye.x - left_eye.x, right_eye.y - left_eye.y), 1e-5)

    yaw = round(((nose.x - eye_mid_x) / eye_dist) * 60.0, 2)
    face_h = max(abs(chin.y - eye_mid_y), 1e-5)
    pitch = round((((nose.y - eye_mid_y) / face_h) - 0.38) * 60.0, 2)
    roll = round(math.degrees(math.atan2(right_eye.y - left_eye.y, right_eye.x - left_eye.x)), 2)
    return {"yaw": yaw, "pitch": pitch, "roll": roll}


class MediaPipeFaceQualityEvaluator:
    """Apache-2.0 MediaPipe FaceLandmarker + OpenCV lighting/sharpness quality gate."""

    def __init__(
        self,
        min_dim: int = 512,
        min_luminance: float = 35.0,
        max_luminance: float = 235.0,
        min_sharpness: float = 20.0,
        min_face_area_ratio: float = 0.08,
    ) -> None:
        self._min_dim = min_dim
        self._min_luminance = min_luminance
        self._max_luminance = max_luminance
        self._min_sharpness = min_sharpness
        self._min_face_area_ratio = min_face_area_ratio

    def evaluate_image(self, image_path: Path) -> QualityGateResult:
        bgr = cv2.imread(str(image_path))
        if bgr is None:
            return QualityGateResult(
                passed=False,
                face_count=0,
                min_resolution_ok=False,
                lighting_score=0.0,
                sharpness_score=0.0,
                rejection_reasons=["unreadable_image"],
            )

        h, w = bgr.shape[:2]
        reasons: list[str] = []
        warnings: list[str] = []

        min_res_ok = w >= self._min_dim and h >= self._min_dim
        if not min_res_ok:
            reasons.append("resolution_below_minimum")
        elif w < 1024 or h < 1024:
            warnings.append("resolution_below_1024")

        ycrcb = cv2.cvtColor(bgr, cv2.COLOR_BGR2YCrCb)
        y_channel = ycrcb[:, :, 0]
        lighting_score = round(float(np.mean(y_channel)), 2)
        if lighting_score < self._min_luminance:
            reasons.append("underexposed")
        elif lighting_score > self._max_luminance:
            reasons.append("overexposed")

        gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
        sharpness_score = round(float(cv2.Laplacian(gray, cv2.CV_64F).var()), 2)
        if sharpness_score < self._min_sharpness:
            reasons.append("too_blurry")

        rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
        faces_landmarks: list[list[Any]] = []
        if hasattr(mp, "solutions"):
            with mp.solutions.face_mesh.FaceMesh(
                static_image_mode=True, max_num_faces=2, min_detection_confidence=0.4
            ) as mesh:
                res = mesh.process(rgb)
                if res.multi_face_landmarks:
                    faces_landmarks = [list(f.landmark) for f in res.multi_face_landmarks]
        else:
            from mediapipe.tasks import python as mp_python
            from mediapipe.tasks.python import vision

            model_path = _ensure_landmarker_model()
            options = vision.FaceLandmarkerOptions(
                base_options=mp_python.BaseOptions(model_asset_path=str(model_path)),
                num_faces=2,
                min_face_detection_confidence=0.4,
            )
            with vision.FaceLandmarker.create_from_options(options) as landmarker:
                mp_img = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
                res = landmarker.detect(mp_img)
                faces_landmarks = [list(f) for f in (res.face_landmarks or [])]

        face_count = len(faces_landmarks)
        head_pose: dict[str, float] | None = None

        if face_count == 0:
            reasons.append("no_face_detected")
        elif face_count > 1:
            reasons.append("multiple_faces_detected")
        else:
            lms = faces_landmarks[0]
            xs = [lm.x for lm in lms]
            ys = [lm.y for lm in lms]
            area_ratio = max(max(xs) - min(xs), 0.0) * max(max(ys) - min(ys), 0.0)
            if area_ratio < self._min_face_area_ratio:
                reasons.append("face_too_small")
            if min(xs) < 0.0 or max(xs) > 1.0 or min(ys) < 0.0 or max(ys) > 1.0:
                reasons.append("landmarks_out_of_bounds")
            head_pose = _estimate_head_pose_from_landmarks(lms)

        return QualityGateResult(
            passed=len(reasons) == 0,
            face_count=face_count,
            min_resolution_ok=min_res_ok,
            lighting_score=lighting_score,
            sharpness_score=sharpness_score,
            head_pose=head_pose,
            rejection_reasons=reasons,
            warnings=warnings,
        )


def evaluate_video_keyframes(
    evaluator: FaceQualityEvaluator,
    frame_paths: list[Path],
    min_pass_ratio: float = 0.5,
) -> QualityGateResult:
    """Run quality gate across extracted video keyframes."""
    if not frame_paths:
        return QualityGateResult(
            passed=False,
            face_count=0,
            min_resolution_ok=False,
            lighting_score=0.0,
            sharpness_score=0.0,
            rejection_reasons=["no_keyframes_extracted"],
        )

    results = [evaluator.evaluate_image(p) for p in frame_paths]
    passing = [r for r in results if r.passed]
    pass_ratio = len(passing) / len(results)
    avg_light = round(sum(r.lighting_score for r in results) / len(results), 2)
    avg_sharp = round(sum(r.sharpness_score for r in results) / len(results), 2)
    sample_pose = passing[0].head_pose if passing else results[0].head_pose

    reasons: list[str] = []
    if pass_ratio < min_pass_ratio:
        reasons.append(f"insufficient_valid_keyframes ({len(passing)}/{len(results)})")

    return QualityGateResult(
        passed=len(reasons) == 0,
        face_count=passing[0].face_count if passing else results[0].face_count,
        min_resolution_ok=all(r.min_resolution_ok for r in results),
        lighting_score=avg_light,
        sharpness_score=avg_sharp,
        head_pose=sample_pose,
        rejection_reasons=reasons,
    )
