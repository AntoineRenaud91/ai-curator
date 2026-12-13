"""Tag one music track with the OpenAI Astra audio model for DJ curation.

Usage: uv run --env-file .env tag_track.py <audio_file>
"""

import os
import sys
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


def main() -> None:
    check_input(sys.argv)


if __name__ == "__main__":
    main()
