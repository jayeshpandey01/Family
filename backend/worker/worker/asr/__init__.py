from worker.asr.faster_whisper_adapter import FasterWhisperTranscriber
from worker.asr.indic_conformer_adapter import IndicConformerTranscriber
from worker.core.config import WorkerSettings
from worker.jobs.media import DeterministicStubTranscriber, TranscriberProtocol


def create_transcriber(settings: WorkerSettings) -> TranscriberProtocol:
    """Select the configured ASR adapter from WorkerSettings."""
    backend = settings.ASR_BACKEND.lower().strip()
    if backend == "faster_whisper":
        return FasterWhisperTranscriber(
            model_size=settings.WHISPER_MODEL_SIZE,
            device=settings.WHISPER_DEVICE,
            compute_type=settings.WHISPER_COMPUTE_TYPE,
            vad_filter=settings.WHISPER_VAD_FILTER,
            beam_size=settings.WHISPER_BEAM_SIZE,
        )
    if backend == "indic_conformer":
        return IndicConformerTranscriber()
    return DeterministicStubTranscriber()
