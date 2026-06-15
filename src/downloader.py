"""Download TikTok videos locally (needed for transcription)."""
from pathlib import Path
from typing import Optional

from .models import Video


def download(video: Video, out_dir: str) -> Optional[str]:
    """Download a single video with yt-dlp. Returns the local path or None."""
    import yt_dlp  # lazy import

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    opts = {
        "outtmpl": str(out / "%(id)s.%(ext)s"),
        "format": "mp4/bestvideo+bestaudio/best",
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
    }
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(video.url, download=True)
            path = ydl.prepare_filename(info)
            video.local_path = path
            return path
    except Exception as e:  # private/deleted/geo-blocked videos shouldn't kill the run
        print(f"  ! download failed for {video.url}: {e}")
        return None
