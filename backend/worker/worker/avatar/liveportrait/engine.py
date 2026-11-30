import io
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import cv2
import numpy as np


@dataclass
class LivePortraitSourceCache:
    """Serialized LivePortrait (MIT) source feature volume and canonical keypoints."""

    feature_volume: np.ndarray  # (1, 32, 16, 64, 64) float32
    kp_source: np.ndarray  # (1, 21, 3) float32
    m_c2o: np.ndarray  # (2, 3) float32
    crop_512_bgr: np.ndarray  # (512, 512, 3) uint8

    def to_npz_bytes(self) -> bytes:
        buf = io.BytesIO()
        np.savez_compressed(
            buf,
            feature_volume=self.feature_volume.astype(np.float16),
            kp_source=self.kp_source.astype(np.float32),
            m_c2o=self.m_c2o.astype(np.float32),
            crop_512_bgr=self.crop_512_bgr.astype(np.uint8),
        )
        return buf.getvalue()

    @classmethod
    def from_npz_bytes(cls, data: bytes) -> "LivePortraitSourceCache":
        with np.load(io.BytesIO(data)) as npz:
            return cls(
                feature_volume=npz["feature_volume"].astype(np.float32),
                kp_source=npz["kp_source"].astype(np.float32),
                m_c2o=npz["m_c2o"].astype(np.float32),
                crop_512_bgr=npz["crop_512_bgr"].astype(np.uint8),
            )


class LivePortraitEngineProtocol(Protocol):
    """Interface for FasterLivePortrait (MIT) ONNX/TensorRT and CPU stub portrait renderers."""

    def extract_source_cache(
        self,
        rgb_256_nchw: np.ndarray,
        m_c2o: np.ndarray,
        crop_512_bgr: np.ndarray,
    ) -> LivePortraitSourceCache: ...

    def render_frame(
        self,
        source_cache: LivePortraitSourceCache,
        exp_delta: np.ndarray,
        retarget_eye: np.ndarray,
        retarget_lip: np.ndarray,
        codec: str = "webp",
    ) -> bytes: ...


class FasterLivePortraitEngine:
    """warmshao/FasterLivePortrait (MIT) ONNX Runtime / TensorRT inference engine."""

    def __init__(self, model_dir: Path | str, use_tensorrt: bool = False) -> None:
        self._model_dir = Path(model_dir)
        self._use_tensorrt = use_tensorrt
        self._sessions: dict[str, object] = {}

    def _load_sessions(self) -> None:
        if self._sessions:
            return
        try:
            import onnxruntime as ort  # type: ignore[import-not-found]
        except ImportError as exc:
            raise RuntimeError(
                "FasterLivePortrait requires onnxruntime-gpu/onnxruntime and MIT ONNX weights; "
                "use DeterministicStubPortraitEngine for CPU/CI hosts"
            ) from exc

        providers = (
            ["TensorrtExecutionProvider", "CUDAExecutionProvider", "CPUExecutionProvider"]
            if self._use_tensorrt
            else ["CUDAExecutionProvider", "CPUExecutionProvider"]
        )
        required = {
            "appearance": self._model_dir / "appearance_feature_extractor.onnx",
            "motion": self._model_dir / "motion_extractor.onnx",
            "warping_spade": self._model_dir / "warping_spade.onnx",
            "stitching": self._model_dir / "stitching.onnx",
        }
        for key, path in required.items():
            if not path.exists():
                raise RuntimeError(f"Missing FasterLivePortrait ONNX weight: {path}")
            self._sessions[key] = ort.InferenceSession(str(path), providers=providers)

    def extract_source_cache(
        self,
        rgb_256_nchw: np.ndarray,
        m_c2o: np.ndarray,
        crop_512_bgr: np.ndarray,
    ) -> LivePortraitSourceCache:
        self._load_sessions()
        app_sess = self._sessions["appearance"]
        mot_sess = self._sessions["motion"]
        f_s = app_sess.run(None, {"img": rgb_256_nchw})[0]  # type: ignore[attr-defined]
        kp_s = mot_sess.run(None, {"img": rgb_256_nchw})[0]  # type: ignore[attr-defined]
        return LivePortraitSourceCache(
            feature_volume=np.asarray(f_s, dtype=np.float32),
            kp_source=np.asarray(kp_s, dtype=np.float32),
            m_c2o=m_c2o,
            crop_512_bgr=crop_512_bgr,
        )

    def render_frame(
        self,
        source_cache: LivePortraitSourceCache,
        exp_delta: np.ndarray,
        retarget_eye: np.ndarray,
        retarget_lip: np.ndarray,
        codec: str = "webp",
    ) -> bytes:
        self._load_sessions()
        kp_driving = source_cache.kp_source + exp_delta
        stitch_sess = self._sessions["stitching"]
        warp_sess = self._sessions["warping_spade"]
        kp_stitched = stitch_sess.run(  # type: ignore[attr-defined]
            None,
            {
                "kp_source": source_cache.kp_source,
                "kp_driving": kp_driving,
                "retarget_eye": retarget_eye,
                "retarget_lip": retarget_lip,
            },
        )[0]
        out_rgb = warp_sess.run(  # type: ignore[attr-defined]
            None,
            {
                "feature_3d": source_cache.feature_volume,
                "kp_source": source_cache.kp_source,
                "kp_driving": kp_stitched,
            },
        )[0]
        img = np.clip(out_rgb[0].transpose(1, 2, 0) * 255.0, 0, 255).astype(np.uint8)
        bgr = cv2.cvtColor(img, cv2.COLOR_RGB2BGR)
        ext = ".webp" if codec == "webp" else ".jpg"
        ok, buf = cv2.imencode(ext, bgr)
        if not ok:
            raise RuntimeError(f"Failed to encode portrait frame as {ext}")
        return buf.tobytes()


class DeterministicStubPortraitEngine:
    """CPU-safe 512x512 WebP/JPEG stub renderer driven by LivePortrait exp deltas."""

    def extract_source_cache(
        self,
        rgb_256_nchw: np.ndarray,
        m_c2o: np.ndarray,
        crop_512_bgr: np.ndarray,
    ) -> LivePortraitSourceCache:
        _ = rgb_256_nchw
        return LivePortraitSourceCache(
            feature_volume=np.zeros((1, 4, 4, 8, 8), dtype=np.float32),
            kp_source=np.zeros((1, 21, 3), dtype=np.float32),
            m_c2o=m_c2o,
            crop_512_bgr=crop_512_bgr,
        )

    def render_frame(
        self,
        source_cache: LivePortraitSourceCache,
        exp_delta: np.ndarray,
        retarget_eye: np.ndarray,
        retarget_lip: np.ndarray,
        codec: str = "webp",
    ) -> bytes:
        canvas = source_cache.crop_512_bgr.copy()
        jaw_open = float(np.clip(abs(exp_delta[0, 19, 1]) * 18.0 + retarget_lip[0, 0], 0.02, 1.0))
        blink = float(np.clip(abs(exp_delta[0, 11, 1]) * 12.0 + (1.0 - retarget_eye[0, 2]), 0.0, 1.0))

        # Subtle animated mouth + eyelid overlay on the 512x512 portrait crop
        mouth_h = max(int(jaw_open * 24), 2)
        cv2.ellipse(canvas, (256, 344), (36, mouth_h), 0, 0, 360, (60, 45, 95), -1)
        eye_h = max(int((1.0 - blink) * 10), 1)
        cv2.ellipse(canvas, (196, 210), (18, eye_h), 0, 0, 360, (35, 35, 45), 2)
        cv2.ellipse(canvas, (316, 210), (18, eye_h), 0, 0, 360, (35, 35, 45), 2)

        ext = ".webp" if codec == "webp" else ".jpg"
        ok, buf = cv2.imencode(ext, canvas)
        if not ok:
            _, buf = cv2.imencode(".jpg", canvas)
        return buf.tobytes()
