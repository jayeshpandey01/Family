from pathlib import Path

import numpy as np

from worker.avatar.liveportrait import MediaPipePortraitCropper


def test_no_non_commercial_insightface_dependency_or_import() -> None:
    worker_root = Path(__file__).resolve().parent.parent
    pyproject_text = (worker_root / "pyproject.toml").read_text(encoding="utf-8").lower()
    assert "insightface" not in pyproject_text
    assert "buffalo_l" not in pyproject_text

    for py_file in (worker_root / "worker").rglob("*.py"):
        content = py_file.read_text(encoding="utf-8").lower()
        assert "import insightface" not in content, f"Forbidden import in {py_file}"
        assert "from insightface" not in content, f"Forbidden import in {py_file}"


def test_mediapipe_portrait_cropper_outputs_256_tensor_and_ratios() -> None:
    # 640x480 synthetic BGR portrait
    img = np.full((480, 640, 3), 180, dtype=np.uint8)
    cropper = MediaPipePortraitCropper()
    res = cropper.crop(img)

    assert res.crop_512_bgr.shape == (512, 512, 3)
    assert res.rgb_256_nchw.shape == (1, 3, 256, 256)
    assert res.rgb_256_nchw.dtype == np.float32
    assert float(res.rgb_256_nchw.min()) >= 0.0
    assert float(res.rgb_256_nchw.max()) <= 1.0
    assert res.m_c2o.shape == (2, 3)
    assert res.eye_ratios.shape == (1, 3)
    assert res.lip_ratios.shape == (1, 2)
