from worker.core.config import WorkerSettings
from worker.voice.adapters import (
    ChatterboxAdapter,
    DeterministicStubTTSAdapter,
    IndicF5Adapter,
    IndicParlerTTSAdapter,
)
from worker.voice.interfaces import INDIC_LANGUAGES, TTSAdapterProtocol


def select_tts_adapter(
    settings: WorkerSettings,
    language: str,
    input_text: str = "",
    requested_provider: str | None = None,
    style_prompt: str | None = None,
) -> TTSAdapterProtocol:
    """Route Indic languages -> IndicF5, English -> Chatterbox, or stub in CI."""
    backend = settings.TTS_BACKEND.lower().strip()
    lang = language.lower().strip()

    if backend == "stub":
        return DeterministicStubTTSAdapter(provider_name=requested_provider or "stub")

    if requested_provider == "indic_parler_tts" or (style_prompt and lang in INDIC_LANGUAGES):
        return IndicParlerTTSAdapter(device=settings.VOICE_DEVICE)

    if backend == "indicf5" or (backend == "auto" and lang in INDIC_LANGUAGES):
        return IndicF5Adapter(model_id=settings.INDICF5_MODEL_ID, device=settings.VOICE_DEVICE)

    has_paralinguistic = any(tag in input_text for tag in ("[laugh]", "[sigh]", "[chuckle]"))
    variant = "original" if has_paralinguistic else settings.CHATTERBOX_VARIANT
    return ChatterboxAdapter(variant=variant, device=settings.VOICE_DEVICE)
