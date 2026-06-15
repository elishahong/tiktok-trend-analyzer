"""Transcribe downloaded videos into scripts with faster-whisper."""
from typing import Optional

_model = None


def _get_model(size: str = "base"):
    global _model
    if _model is None:
        from faster_whisper import WhisperModel  # lazy: downloads model on first use
        _model = WhisperModel(size, device="auto", compute_type="auto")
    return _model


def transcribe(path: str, model_size: str = "base") -> Optional[str]:
    """Return the spoken script of a video file, or None on failure."""
    try:
        model = _get_model(model_size)
        segments, _info = model.transcribe(path, vad_filter=True)
        return " ".join(seg.text.strip() for seg in segments).strip()
    except ImportError:
        print("  ! faster-whisper not installed — skipping transcription "
              "(pip install faster-whisper)")
        return None
    except Exception as e:
        print(f"  ! transcription failed for {path}: {e}")
        return None
