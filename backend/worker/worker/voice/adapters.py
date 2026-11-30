import asyncio
import io
import math
import struct
import time
import wave
from pathlib import Path

from worker.core.logging import get_logger
from worker.voice.interfaces import VoiceSynthesizeRequest, VoiceSynthesizeResult

logger = get_logger(__name__)


def _build_pcm_wav(duration_sec: float, sample_rate: int = 24000, freq: float = 220.0) -> bytes:
    """Generate a valid 24 kHz mono 16-bit PCM WAV buffer with a smooth envelope."""
    num_samples = max(int(duration_sec * sample_rate), 2400)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        frames = bytearray()
        for i in range(num_samples):
            t = i / sample_rate
            env = math.sin(math.pi * min(1.0, i / max(num_samples - 1, 1)))
            sample = int(8000 * env * math.sin(2.0 * math.pi * freq * t))
            frames.extend(struct.pack("<h", sample))
        wf.writeframes(bytes(frames))
    return buf.getvalue()


def _encode_float_audio_to_wav(samples: object, sample_rate: int = 24000) -> tuple[bytes, int]:
    """Convert numpy/torch 1D float32 audio [-1, 1] to 24 kHz mono PCM16 WAV bytes."""
    import numpy as np

    arr = np.asarray(samples, dtype=np.float32).squeeze()
    arr = np.clip(arr, -1.0, 1.0)
    pcm16 = (arr * 32767.0).astype(np.int16)
    duration_ms = max(int((len(pcm16) / max(sample_rate, 1)) * 1000), 100)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm16.tobytes())
    return buf.getvalue(), duration_ms


def _resolve_device(device: str) -> str:
    if device != "auto":
        return device
    try:
        import torch  # type: ignore[import-not-found]

        return "cuda" if torch.cuda.is_available() else "cpu"
    except ImportError:
        return "cpu"


class DeterministicStubTTSAdapter:
    """CPU-only deterministic 24 kHz WAV generator for CI and offline verification."""

    def __init__(self, provider_name: str = "stub") -> None:
        self.provider_name = provider_name

    async def synthesize(self, req: VoiceSynthesizeRequest) -> VoiceSynthesizeResult:
        t0 = time.perf_counter()
        duration_sec = min(max(len(req.text) * 0.06, 0.5), 15.0)
        wav_bytes = await asyncio.to_thread(_build_pcm_wav, duration_sec, 24000)
        elapsed_sec = max(time.perf_counter() - t0, 1e-4)
        duration_ms = int(duration_sec * 1000)
        return VoiceSynthesizeResult(
            audio_bytes_wav=wav_bytes,
            sample_rate_hz=24000,
            duration_ms=duration_ms,
            rtf=round(elapsed_sec / duration_sec, 4),
            ttfa_ms=round(elapsed_sec * 1000, 2),
            provider=self.provider_name,
        )


class IndicF5Adapter:
    """AI4Bharat/IndicF5 (MIT code + weights) zero-shot Indic voice cloning adapter."""

    provider_name = "indicf5"

    def __init__(self, model_id: str = "ai4bharat/IndicF5", device: str = "auto") -> None:
        if "swivid" in model_id.lower():
            raise RuntimeError("License violation: SWivid/F5-TTS CC-BY-NC-4.0 weights forbidden")
        self._model_id = model_id
        self._device = device
        self._model = None

    def _synthesize_sync(self, req: VoiceSynthesizeRequest) -> tuple[bytes, int]:
        try:
            from transformers import AutoModel  # type: ignore[import-not-found]
        except ImportError as exc:
            raise RuntimeError(
                f"IndicF5 ({self._model_id}) requires GPU runtime with transformers/IndicF5 weights; "
                "set TTS_BACKEND=stub for CPU/CI hosts"
            ) from exc

        if self._model is None:
            self._model = AutoModel.from_pretrained(self._model_id, trust_remote_code=True)
            dev = _resolve_device(self._device)
            if dev == "cuda":
                self._model = self._model.to(dev)

        ref_path = str(Path(req.reference_audio_path))
        audio = self._model(
            req.text,
            ref_audio_path=ref_path,
            ref_text=req.reference_text,
        )
        return _encode_float_audio_to_wav(audio, sample_rate=24000)

    async def synthesize(self, req: VoiceSynthesizeRequest) -> VoiceSynthesizeResult:
        t0 = time.perf_counter()
        logger.info("indicf5_synthesize", model_id=self._model_id, language=req.language)
        wav_bytes, duration_ms = await asyncio.to_thread(self._synthesize_sync, req)
        elapsed_sec = max(time.perf_counter() - t0, 1e-4)
        return VoiceSynthesizeResult(
            audio_bytes_wav=wav_bytes,
            sample_rate_hz=24000,
            duration_ms=duration_ms,
            rtf=round(elapsed_sec / max(duration_ms / 1000.0, 1e-4), 4),
            ttfa_ms=round(elapsed_sec * 1000, 2),
            provider=self.provider_name,
        )


class ChatterboxAdapter:
    """resemble-ai/chatterbox (MIT) expressive English TTS adapter (Original & Turbo)."""

    def __init__(self, variant: str = "turbo", device: str = "auto") -> None:
        self._variant = variant
        self._device = device
        self.provider_name = "chatterbox_turbo" if variant == "turbo" else "chatterbox"
        self._model = None

    def _synthesize_sync(self, req: VoiceSynthesizeRequest) -> tuple[bytes, int]:
        try:
            if self._variant == "turbo":
                from chatterbox.tts_turbo import (  # type: ignore[import-not-found]
                    ChatterboxTurboTTS as ChatterboxCls,
                )
            else:
                from chatterbox.tts import (  # type: ignore[import-not-found]
                    ChatterboxTTS as ChatterboxCls,
                )
        except ImportError as exc:
            raise RuntimeError(
                f"Chatterbox ({self._variant}) requires GPU runtime with chatterbox-tts; "
                "set TTS_BACKEND=stub for CPU/CI hosts"
            ) from exc

        dev = _resolve_device(self._device)
        if self._model is None:
            self._model = ChatterboxCls.from_pretrained(device=dev)

        wav = self._model.generate(
            req.text,
            audio_prompt_path=str(req.reference_audio_path),
        )
        sr = int(getattr(self._model, "sr", 24000))
        return _encode_float_audio_to_wav(wav.cpu().numpy() if hasattr(wav, "cpu") else wav, sr)

    async def synthesize(self, req: VoiceSynthesizeRequest) -> VoiceSynthesizeResult:
        t0 = time.perf_counter()
        logger.info("chatterbox_synthesize", variant=self._variant, language=req.language)
        wav_bytes, duration_ms = await asyncio.to_thread(self._synthesize_sync, req)
        elapsed_sec = max(time.perf_counter() - t0, 1e-4)
        return VoiceSynthesizeResult(
            audio_bytes_wav=wav_bytes,
            sample_rate_hz=24000,
            duration_ms=duration_ms,
            rtf=round(elapsed_sec / max(duration_ms / 1000.0, 1e-4), 4),
            ttfa_ms=round(elapsed_sec * 1000, 2),
            provider=self.provider_name,
        )


class IndicParlerTTSAdapter:
    """ai4bharat/indic-parler-tts (Apache-2.0) style-controlled Indic TTS adapter."""

    provider_name = "indic_parler_tts"

    def __init__(self, device: str = "auto") -> None:
        self._device = device
        self._model = None
        self._tokenizer = None
        self._desc_tokenizer = None

    def _synthesize_sync(self, req: VoiceSynthesizeRequest) -> tuple[bytes, int]:
        try:
            import torch  # type: ignore[import-not-found]
            from parler_tts import ParlerTTSForConditionalGeneration  # type: ignore[import-not-found]
            from transformers import AutoTokenizer  # type: ignore[import-not-found]
        except ImportError as exc:
            raise RuntimeError(
                "Indic-Parler-TTS requires GPU runtime with parler-tts weights; "
                "set TTS_BACKEND=stub for CPU/CI hosts"
            ) from exc

        dev = _resolve_device(self._device)
        if self._model is None:
            model_id = "ai4bharat/indic-parler-tts"
            self._model = ParlerTTSForConditionalGeneration.from_pretrained(model_id).to(dev)
            self._tokenizer = AutoTokenizer.from_pretrained(model_id)
            self._desc_tokenizer = AutoTokenizer.from_pretrained(
                self._model.config.text_encoder._name_or_path
            )

        desc = req.style_prompt or "A warm, clear, expressive speaker with natural pacing."
        input_ids = self._desc_tokenizer(desc, return_tensors="pt").to(dev)
        prompt_ids = self._tokenizer(req.text, return_tensors="pt").to(dev)
        with torch.inference_mode():
            generation = self._model.generate(
                input_ids=input_ids.input_ids,
                attention_mask=input_ids.attention_mask,
                prompt_input_ids=prompt_ids.input_ids,
                prompt_attention_mask=prompt_ids.attention_mask,
            )
        audio = generation.cpu().numpy().squeeze()
        sr = int(getattr(self._model.config, "sampling_rate", 24000))
        return _encode_float_audio_to_wav(audio, sample_rate=sr)

    async def synthesize(self, req: VoiceSynthesizeRequest) -> VoiceSynthesizeResult:
        t0 = time.perf_counter()
        logger.info("indic_parler_tts_synthesize", language=req.language)
        wav_bytes, duration_ms = await asyncio.to_thread(self._synthesize_sync, req)
        elapsed_sec = max(time.perf_counter() - t0, 1e-4)
        return VoiceSynthesizeResult(
            audio_bytes_wav=wav_bytes,
            sample_rate_hz=24000,
            duration_ms=duration_ms,
            rtf=round(elapsed_sec / max(duration_ms / 1000.0, 1e-4), 4),
            ttfa_ms=round(elapsed_sec * 1000, 2),
            provider=self.provider_name,
        )
