"""Stage 0: convert uploaded media to 16 kHz mono wav and log stream offsets."""
import json
import logging
import subprocess
import wave
from pathlib import Path

from app import config

log = logging.getLogger(__name__)


class MediaTooLong(ValueError):
    """The audio runs past config.MAX_MEDIA_S: refused (api.py answers 422 video_too_long)."""

    def __init__(self, seconds, limit_s):
        super().__init__(f"audio is at least {seconds:.0f} s long; the limit is {limit_s} s")
        self.seconds, self.limit_s = seconds, limit_s


def _ffprobe(path):
    cmd = [
        "ffprobe", "-v", "error",
        "-show_entries", "stream=codec_type,codec_name,start_time,duration",
        "-show_entries", "format=duration,start_time",
        "-of", "json", str(path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=True)
    return json.loads(res.stdout)


def _to_float(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None  # ffprobe reports "N/A" for webm fields it can't determine

def fetch_media(uri, dest_dir):
    """Return a local file for a local path or a gs:// URI."""
    uri = str(uri)
    if not uri.startswith("gs://"):
        return Path(uri)
    from urllib.parse import urlparse
    from google.cloud import storage
    p = urlparse(uri)
    local = Path(dest_dir) / Path(p.path).name
    storage.Client().bucket(p.netloc).blob(p.path.lstrip("/")).download_to_filename(str(local))
    return local

def prep_audio(media_path, out_dir):
    """Returns {wav_path, duration_s, stream_offsets}; raises MediaTooLong past config.MAX_MEDIA_S."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    media_path = fetch_media(media_path, out_dir)
    if not media_path.exists():
        raise FileNotFoundError(media_path)
    wav_path = out_dir / "audio_16k.wav"

    # Log start offsets so we can tell if audio and video are misaligned
    info = _ffprobe(media_path)
    offsets = {s["codec_type"]: _to_float(s.get("start_time"))
               for s in info.get("streams", [])}
    log.info("stream start offsets: %s", offsets)

    if "audio" not in offsets:
        raise ValueError("no audio stream found in media file")

    # 16 kHz, mono, 16-bit PCM wav (-vn drops the video). -t stops just past the limit, so a
    # 40-minute upload is cut after ~10 minutes of audio and refused below, not converted in full.
    # -t compares timestamps, and a file can freeze them (every packet at one time): asetpts rebuilds them
    # from the sample count, and -fs caps the wav's bytes outright, so a tiny upload can't unpack hours of
    # audio into the in-memory /tmp before it is refused.
    limit = config.MAX_MEDIA_S
    max_bytes = (limit + 2) * 16000 * 2 + 4096
    cmd = ["ffmpeg", "-y", "-i", str(media_path), "-vn", "-af", "asetpts=N/SR/TB", "-t", str(limit + 2),
           "-fs", str(max_bytes), "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(wav_path)]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"ffmpeg failed: {res.stderr[-500:]}")

    # Browser webm often has no duration metadata, so measure the wav instead
    duration = _to_float(_ffprobe(wav_path).get("format", {}).get("duration"))
    if duration is None:
        with wave.open(str(wav_path)) as w:
            duration = w.getnframes() / w.getframerate()
    # whole seconds, like the page (600.9 s still passes)
    if int(duration) > limit:
        raise MediaTooLong(duration, limit)

    return {
        "wav_path": str(wav_path),
        "duration_s": duration,
        "stream_offsets": offsets,
    }