"""Tag one music track with the OpenAI Astra audio model for DJ curation.

Usage: uv run --env-file .env tag_track.py <audio_file>
"""

import base64
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import NoReturn

SENT_AS_IS = {
    ".wav": "audio/wav",
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".ogg": "audio/ogg",
    ".webm": "audio/webm",
}
CONVERTED = (".flac", ".aif", ".aiff")
MAX_BASE64_BYTES = 50 * 1024 * 1024


def fail(message: str) -> NoReturn:
    print(f"error: {message}", file=sys.stderr)
    sys.exit(1)


def check_input(argv: list[str]) -> Path:
    if len(argv) != 2:
        fail("usage: uv run --env-file .env tag_track.py <audio_file>")
    if not os.environ.get("OPENAI_API_KEY"):
        fail("OPENAI_API_KEY is not set (copy .env.example to .env and fill it in)")
    track = Path(argv[1])
    if not track.is_file():
        fail(f"file not found: {track}")
    if track.suffix.lower() not in (*SENT_AS_IS, *CONVERTED):
        accepted = ", ".join((*SENT_AS_IS, *CONVERTED))
        fail(f"unsupported extension {track.suffix!r}; accepted: {accepted}")
    return track


def prepare_audio(track: Path, workdir: Path) -> Path:
    """Return the file to send: the track itself, or an mp3 copy in workdir."""
    if track.suffix.lower() in SENT_AS_IS:
        return track
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        fail(f"ffmpeg is needed to convert {track.suffix} files: brew install ffmpeg")
    mp3 = workdir / f"{track.stem}.mp3"
    result = subprocess.run(
        [ffmpeg, "-v", "error", "-nostdin", "-i", str(track), "-vn"]
        + ["-codec:a", "libmp3lame", "-b:a", "192k", str(mp3)],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        fail(f"ffmpeg could not convert {track}:\n{result.stderr.strip()}")
    return mp3


def to_data_url(audio: Path) -> str:
    base64_size = 4 * -(-audio.stat().st_size // 3)
    if base64_size > MAX_BASE64_BYTES:
        mib = base64_size / 1024 / 1024
        fail(f"{audio.name} is {mib:.1f} MiB once base64-encoded; the limit is 50 MiB")
    encoded = base64.b64encode(audio.read_bytes()).decode("ascii")
    return f"data:{SENT_AS_IS[audio.suffix.lower()]};base64,{encoded}"


def main() -> None:
    track = check_input(sys.argv)
    with tempfile.TemporaryDirectory(prefix="astra-tagger-") as workdir:
        to_data_url(prepare_audio(track, Path(workdir)))


if __name__ == "__main__":
    main()
