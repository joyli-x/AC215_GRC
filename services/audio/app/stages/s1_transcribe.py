"""Stage 1: transcribe with faster-whisper (via whisperx) and word-align."""
import logging
import os

log = logging.getLogger(__name__)

DEVICE = "cpu"
MODEL_NAME = os.environ.get("WHISPER_MODEL", "base")
COMPUTE_TYPE = "int8"
LANGUAGE = "en"

# Disfluency-priming prompt: nudges Whisper to keep "um"/"uh" instead of cleaning them
INITIAL_PROMPT = "Umm, let me think like, hmm... Okay, here's what I'm, like, thinking. Uh, so, yeah."

_asr_model = None
_align_model = None
_align_meta = None


def _whisperx():
    # Imported here, not at the top, so the rest of the service (and its tests)
    # can load without pulling in torch + WhisperX until we actually transcribe.
    import whisperx
    return whisperx


def load_models():
    """Call once at startup, not per request."""
    global _asr_model, _align_model, _align_meta
    if _asr_model is not None:
        return
    whisperx = _whisperx()
    log.info("loading whisper model %s", MODEL_NAME)
    _asr_model = whisperx.load_model(
        MODEL_NAME, DEVICE, compute_type=COMPUTE_TYPE, language=LANGUAGE,
        asr_options={"initial_prompt": INITIAL_PROMPT},
    )
    log.info("loading alignment model")
    _align_model, _align_meta = whisperx.load_align_model(
        language_code=LANGUAGE, device=DEVICE
    )


def transcribe_and_align(wav_path):
    """Returns {"language", "segments": [{start,end,text,words:[...]}]} in wav time."""
    load_models()
    if _asr_model is None or _align_model is None:
        raise RuntimeError("WhisperX models failed to load")
    whisperx = _whisperx()
    audio = whisperx.load_audio(wav_path)
    result = _asr_model.transcribe(audio, batch_size=8, language=LANGUAGE)
    aligned = whisperx.align(
        result["segments"], _align_model, _align_meta, audio, DEVICE,
        return_char_alignments=False,
    )
    return {"language": LANGUAGE, "segments": aligned["segments"]}