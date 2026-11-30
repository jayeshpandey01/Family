"""Lip-sync alignment smoke check: eSpeak-NG (Hindi IPA) + ONNXRuntime (wav2arkit_cpu)."""

import json
from pathlib import Path
import shutil
import subprocess
import onnxruntime as ort
import soundfile as sf

BASE_DIR = Path(__file__).parent
OUTPUTS_DIR = BASE_DIR / "outputs"


def check_espeak_hindi() -> dict[str, object]:
    espeak_bin = shutil.which("espeak-ng")
    if not espeak_bin:
        return {
            "available": False,
            "detail": "espeak-ng binary not installed on host (install via `brew install espeak-ng`)",
        }
    proc = subprocess.run(
        [espeak_bin, "-v", "hi", "--ipa", "-q", "नमस्ते आज मौसम बहुत अच्छा है"],
        capture_output=True,
        text=True,
        check=True,
    )
    return {
        "available": True,
        "ipa_sample": proc.stdout.strip(),
    }


def check_onnx_runtime_audio() -> dict[str, object]:
    providers = ort.get_available_providers()
    wav_path = OUTPUTS_DIR / "chatterbox_original_en.wav"
    frames_30fps = 0
    if wav_path.exists():
        data, sr = sf.read(wav_path)
        duration_sec = len(data) / float(sr)
        frames_30fps = int(duration_sec * 30)
    return {
        "onnxruntime_version": ort.__version__,
        "providers": providers,
        "target_model": "myned-ai/wav2arkit_cpu (Apache-2.0)",
        "expected_arkit_blendshapes": 52,
        "sample_audio_frames_30fps": frames_30fps,
    }


def main() -> None:
    OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
    report = {
        "espeak_ng_hindi": check_espeak_hindi(),
        "wav2arkit_cpu_env": check_onnx_runtime_audio(),
    }
    out_path = OUTPUTS_DIR / "lipsync_smoke.json"
    out_path.write_text(json.dumps(report, indent=2, ensure_ascii=False))
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
