"""MediaPipe Face Landmarker (Apache-2.0) + ffmpeg preprocessing script.

Strictly avoids InsightFace (non-commercial buffalo_l).
"""

import json
from pathlib import Path
import subprocess
import time
import cv2
import mediapipe as mp
import numpy as np

BASE_DIR = Path(__file__).parent
INPUTS_DIR = BASE_DIR / "inputs"
OUTPUTS_DIR = BASE_DIR / "outputs" / "preprocessed"


def check_image_quality(image_bgr: np.ndarray) -> dict[str, float | bool]:
    """Evaluate blur (Laplacian variance) and brightness on an input image."""
    gray = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2GRAY)
    blur_score = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    mean_luminance = float(np.mean(gray))
    return {
        "blur_laplacian_var": round(blur_score, 2),
        "mean_luminance": round(mean_luminance, 2),
        "lighting_ok": 45.0 <= mean_luminance <= 230.0,
    }


def _ensure_face_landmarker_model(model_path: Path) -> Path:
    if not model_path.exists():
        import urllib.request

        url = (
            "https://storage.googleapis.com/mediapipe-models/"
            "face_landmarker/face_landmarker/float16/1/face_landmarker.task"
        )
        urllib.request.urlretrieve(url, model_path)
    return model_path


def detect_face_mediapipe(image_bgr: np.ndarray) -> dict[str, object]:
    """Run MediaPipe FaceLandmarker (Apache-2.0) to check face presence & landmarks."""
    image_rgb = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2RGB)
    if hasattr(mp, "solutions"):
        mp_face_detection = mp.solutions.face_detection
        with mp_face_detection.FaceDetection(model_selection=1, min_detection_confidence=0.3) as det:
            result = det.process(image_rgb)
            detections = result.detections or []
            return {
                "backend": "mediapipe-apache-2.0-solutions",
                "faces_detected": len(detections),
                "confidence": round(float(detections[0].score[0]), 4) if detections else 0.0,
            }

    from mediapipe.tasks import python as mp_python
    from mediapipe.tasks.python import vision

    model_path = _ensure_face_landmarker_model(OUTPUTS_DIR / "face_landmarker.task")
    base_options = mp_python.BaseOptions(model_asset_path=str(model_path))
    options = vision.FaceLandmarkerOptions(
        base_options=base_options,
        num_faces=1,
        min_face_detection_confidence=0.3,
    )
    with vision.FaceLandmarker.create_from_options(options) as landmarker:
        mp_image = mp.Image(image_format=mp.ImageFormat.SRGB, data=image_rgb)
        result = landmarker.detect(mp_image)
        faces = result.face_landmarks or []
        return {
            "backend": "mediapipe-apache-2.0-tasks-face-landmarker",
            "faces_detected": len(faces),
            "landmarks_count": len(faces[0]) if faces else 0,
        }


def extract_video_assets(video_path: Path, out_dir: Path) -> dict[str, object]:
    """Extract 16 kHz mono WAV audio and sampled PNG frames via ffmpeg."""
    frames_dir = out_dir / "frames"
    frames_dir.mkdir(parents=True, exist_ok=True)
    audio_path = out_dir / "audio_16k.wav"

    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-i",
            str(video_path),
            "-vn",
            "-acodec",
            "pcm_s16le",
            "-ar",
            "16000",
            "-ac",
            "1",
            str(audio_path),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-i",
            str(video_path),
            "-vf",
            "fps=5",
            str(frames_dir / "frame_%04d.png"),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    frame_count = len(list(frames_dir.glob("frame_*.png")))
    return {
        "audio_16k_wav": str(audio_path),
        "audio_bytes": audio_path.stat().st_size if audio_path.exists() else 0,
        "extracted_frames_5fps": frame_count,
    }


def main() -> None:
    OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()

    photo_path = INPUTS_DIR / "test_photo.png"
    video_path = INPUTS_DIR / "test_video.mp4"

    image_bgr = cv2.imread(str(photo_path))
    if image_bgr is None:
        raise FileNotFoundError(f"Missing {photo_path}; run generate_sample_inputs.py first")

    h, w = image_bgr.shape[:2]
    quality = check_image_quality(image_bgr)
    face_info = detect_face_mediapipe(image_bgr)
    video_assets = extract_video_assets(video_path, OUTPUTS_DIR)

    metrics = {
        "photo_resolution": f"{w}x{h}",
        "quality": quality,
        "mediapipe": face_info,
        "video_extraction": video_assets,
        "preprocess_time_sec": round(time.perf_counter() - t0, 3),
    }

    out_json = OUTPUTS_DIR / "preprocess_metrics.json"
    out_json.write_text(json.dumps(metrics, indent=2))
    print(json.dumps(metrics, indent=2))


if __name__ == "__main__":
    main()
