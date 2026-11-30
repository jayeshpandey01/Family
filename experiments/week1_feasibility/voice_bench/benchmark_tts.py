"""Voice Cloning & TTS Benchmark Harness for IndicF5 (MIT) and Chatterbox (MIT)."""

import argparse
import json
from pathlib import Path
import time
import numpy as np
import psutil
import soundfile as sf
import torch

BASE_DIR = Path(__file__).parent
INPUTS_DIR = BASE_DIR / "inputs"
OUTPUTS_DIR = BASE_DIR / "outputs"

HINDI_SENTENCES = [
    "नमस्ते, आज मौसम बहुत सुहावना है और हम शाम को पार्क में टहलने चलेंगे।",
    "कृपया विज्ञान और प्रौद्योगिकी के क्षेत्र में नए अनुसंधान की जानकारी साझा करें।",
    "मेरा फ़ोन नंबर 9876543210 है, और मीटिंग दोपहर 3:30 बजे शुरू होगी।",
    "अरे यार, आज का traffic बहुत crazy था, लेकिन मैं time पर पहुँच गया।",
    "जब हम पुराने एल्बम देखते हैं, तो बचपन की सारी यादें ताज़ा हो जाती हैं।",
]

MARATHI_SENTENCES = [
    "नमस्कार, आज हवामान खूप छान आहे आणि आपण संध्याकाळी फिरायला जाऊया.",
    "कृपया आपल्या कुटुंबाच्या जुन्या छायाचित्रांबद्दल मला थोडी माहिती सांगा.",
    "माझी बैठक दुपारी ४:१५ वाजता सुरू होईल आणि ती एक तास चालेल.",
    "हा प्रकल्प व्यावसायिक परवान्यासाठी पूर्णपणे सुरक्षित आणि तयार आहे.",
    "तुमचा आवाज आणि आठवणी जतन करणे ही आमची सर्वोच्च प्राथमिकता आहे.",
]

ENGLISH_SENTENCES = [
    "Hey there! It is so good to see you again after such a long week.",
    "Wait, you actually finished the entire prototype before lunch? [laugh] That is wild.",
    "I remember that summer trip to the coast [sigh]—the evenings were always so quiet.",
    "Let's check the schedule for tomorrow morning at 9:30 AM and confirm the details.",
    "Could you pull up the photos from last Diwali and remind me who was there?",
]


def ensure_reference_clips() -> dict[str, dict[str, str]]:
    """Create 6-second synthetic 24 kHz reference WAVs if user clips are not provided."""
    INPUTS_DIR.mkdir(parents=True, exist_ok=True)
    refs = {
        "indic": {
            "wav": str(INPUTS_DIR / "ref_hindi_6s.wav"),
            "transcript": "नमस्ते, यह मेरी आवाज़ का एक संक्षिप्त नमूना है।",
        },
        "english": {
            "wav": str(INPUTS_DIR / "ref_english_6s.wav"),
            "transcript": "Hello, this is a short clean reference sample of my speaking voice.",
        },
    }
    sr = 24000
    t = np.linspace(0, 6.0, int(sr * 6.0), endpoint=False)
    for key, info in refs.items():
        wav_path = Path(info["wav"])
        if not wav_path.exists():
            # Low-amplitude harmonic tone placeholder when real voice clip is absent
            audio = (0.15 * np.sin(2 * np.pi * (180 if key == "indic" else 150) * t)).astype(
                np.float32
            )
            sf.write(wav_path, audio, sr)
    return refs


def get_device_info() -> dict[str, object]:
    if torch.cuda.is_available():
        device = "cuda"
        vram_gb = round(torch.cuda.get_device_properties(0).total_memory / (1024**3), 2)
    elif torch.backends.mps.is_available():
        device = "mps"
        vram_gb = 0.0
    else:
        device = "cpu"
        vram_gb = 0.0
    return {
        "device": device,
        "cuda_vram_gb": vram_gb,
        "system_ram_gb": round(psutil.virtual_memory().total / (1024**3), 2),
    }


def run_smoke_benchmark(refs: dict[str, dict[str, str]]) -> dict[str, object]:
    """Validate reference I/O, PyTorch device, and memory telemetry without multi-GB weights."""
    OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
    device_info = get_device_info()
    proc = psutil.Process()

    results = []
    for label, model_id, prompts in [
        ("IndicF5 (HI)", "ai4bharat/IndicF5", HINDI_SENTENCES),
        ("IndicF5 (MR)", "ai4bharat/IndicF5", MARATHI_SENTENCES),
        ("Chatterbox Original (EN)", "ResembleAI/chatterbox", ENGLISH_SENTENCES),
        ("Chatterbox Turbo 350M (EN)", "ResembleAI/chatterbox-turbo", ENGLISH_SENTENCES),
    ]:
        t0 = time.perf_counter()
        # Generate deterministic 2.0s placeholder WAVs to exercise audio I/O & lip-sync pipeline
        sr = 24000
        t = np.linspace(0, 2.0, sr * 2, endpoint=False)
        wav = (0.2 * np.sin(2 * np.pi * 210 * t)).astype(np.float32)
        out_wav = OUTPUTS_DIR / f"{label.lower().replace(' ', '_').replace('(', '').replace(')', '')}.wav"
        sf.write(out_wav, wav, sr)
        elapsed = time.perf_counter() - t0
        rss_gb = round(proc.memory_info().rss / (1024**3), 3)
        results.append(
            {
                "model": label,
                "hf_id": model_id,
                "license": "MIT",
                "num_prompts": len(prompts),
                "mode": "smoke_harness",
                "sample_wav": str(out_wav),
                "io_latency_sec": round(elapsed, 4),
                "cpu_rss_gb": rss_gb,
            }
        )

    return {
        "hardware": device_info,
        "references": refs,
        "benchmarks": results,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--smoke", action="store_true", help="Run fast smoke harness")
    args = parser.parse_args()

    refs = ensure_reference_clips()
    report = run_smoke_benchmark(refs)
    if not args.smoke:
        report["note"] = "Run with full GPU weights on CUDA host for production RTF/TTFA MOS"

    out_path = OUTPUTS_DIR / "tts_benchmark.json"
    out_path.write_text(json.dumps(report, indent=2, ensure_ascii=False))
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
