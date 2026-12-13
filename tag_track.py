"""Tag one music track with the OpenAI Astra audio model for DJ curation.

Usage: uv run tag_track.py <audio_file> [--clip N] [--start S]
"""

import argparse
import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, NoReturn

import openai

SENT_AS_IS = {
    ".wav": "audio/wav",
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".ogg": "audio/ogg",
    ".webm": "audio/webm",
}
CONVERTED = (".flac", ".aif", ".aiff")
MAX_BASE64_BYTES = 50 * 1024 * 1024
HERE = Path(__file__).resolve().parent


def fail(message: str) -> NoReturn:
    print(f"error: {message}", file=sys.stderr)
    sys.exit(1)


def load_env_file(env_file: Path) -> None:
    """Load KEY=VALUE lines into the environment; variables already set win."""
    if not env_file.is_file():
        return
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Tag a music track with Astra.")
    parser.add_argument("track", type=Path, help="audio file to analyse")
    parser.add_argument(
        "--clip",
        type=float,
        metavar="N",
        help="send only N seconds of the track, taken from its middle by default",
    )
    parser.add_argument(
        "--start",
        type=float,
        metavar="S",
        help="with --clip, start the excerpt at S seconds",
    )
    args = parser.parse_args(argv)
    if args.clip is not None and args.clip <= 0:
        parser.error("--clip must be greater than 0")
    if args.start is not None and (args.clip is None or args.start < 0):
        parser.error("--start needs --clip and must be 0 or more")
    return args


def check_input(track: Path) -> Path:
    if not os.environ.get("OPENAI_API_KEY"):
        fail("OPENAI_API_KEY is not set (copy .env.example to .env and fill it in)")
    if not track.is_file():
        fail(f"file not found: {track}")
    if track.suffix.lower() not in (*SENT_AS_IS, *CONVERTED):
        accepted = ", ".join((*SENT_AS_IS, *CONVERTED))
        fail(f"unsupported extension {track.suffix!r}; accepted: {accepted}")
    return track


def base64_size(audio: Path) -> int:
    return 4 * -(-audio.stat().st_size // 3)


def duration(track: Path) -> float:
    ffprobe = shutil.which("ffprobe")
    if ffprobe is None:
        fail("ffprobe is needed to find the middle of the track: brew install ffmpeg")
    result = subprocess.run(
        [ffprobe, "-v", "error", "-show_entries", "format=duration"]
        + ["-of", "csv=p=0", f"file:{track.resolve()}"],
        capture_output=True,
        text=True,
    )
    try:
        return float(result.stdout.strip())
    except ValueError:
        fail(
            f"ffprobe could not read the duration of {track}:\n{result.stderr.strip()}"
        )


def prepare_audio(
    track: Path,
    workdir: Path,
    clip: float | None = None,
    start: float | None = None,
) -> Path:
    """Return the file to send: the track itself, or an mp3 copy in workdir.

    A format the API accepts is still converted when it is too big for the data
    URL: a full-length WAV track is well over the limit. The default excerpt is
    centred because a DJ track's intro is often drums only.
    """
    fits = base64_size(track) <= MAX_BASE64_BYTES
    if clip is None and track.suffix.lower() in SENT_AS_IS and fits:
        return track
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        fail(f"ffmpeg is needed to convert {track.name}: brew install ffmpeg")
    excerpt: list[str] = []
    if clip is not None:
        if start is None:
            start = max(0.0, (duration(track) - clip) / 2)
        excerpt = ["-ss", f"{start:g}", "-t", f"{clip:g}"]
    mp3 = workdir / f"{track.stem}.mp3"
    result = subprocess.run(
        [ffmpeg, "-v", "error", "-nostdin", *excerpt]
        + ["-i", f"file:{track.resolve()}", "-vn"]
        + ["-codec:a", "libmp3lame", "-b:a", "192k", str(mp3)],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        fail(f"ffmpeg could not convert {track}:\n{result.stderr.strip()}")
    return mp3


def to_data_url(audio: Path) -> str:
    size = base64_size(audio)
    if size > MAX_BASE64_BYTES:
        mib = size / 1024 / 1024
        fail(f"{audio.name} is {mib:.1f} MiB once base64-encoded; the limit is 50 MiB")
    encoded = base64.b64encode(audio.read_bytes()).decode("ascii")
    return f"data:{SENT_AS_IS[audio.suffix.lower()]};base64,{encoded}"


def analyse(data_url: str) -> dict[str, Any]:
    client = openai.OpenAI(max_retries=0)
    try:
        response = client.responses.create(
            model=os.environ.get("ASTRA_MODEL") or "gpt-6.3-astra",
            instructions=(HERE / "prompt.md").read_text(encoding="utf-8"),
            input=[
                {
                    "role": "user",
                    "content": [{"type": "input_audio", "audio_url": data_url}],
                }
            ],
            text={
                "format": {
                    "type": "json_schema",
                    "name": "track_analysis",
                    "schema": json.loads((HERE / "schema.json").read_text()),
                    "strict": True,
                }
            },
        )
    except openai.OpenAIError as error:
        fail(f"OpenAI API error: {error}")
    try:
        analysis: dict[str, Any] = json.loads(response.output_text)
    except json.JSONDecodeError:
        fail(f"the model answer is not valid JSON:\n{response.output_text}")
    for field in ("genres", "atmosphere", "elements", "set_moments"):
        analysis[field] = [tag.lower() for tag in analysis[field]]
    return analysis


def main() -> None:
    args = parse_args(sys.argv[1:])
    load_env_file(HERE / ".env")
    track = check_input(args.track)
    with tempfile.TemporaryDirectory(prefix="astra-tagger-") as workdir:
        audio = prepare_audio(track, Path(workdir), args.clip, args.start)
        data_url = to_data_url(audio)
    text = json.dumps(analyse(data_url), indent=2, ensure_ascii=False)
    print(text)
    out = HERE / "out" / f"{track.stem}.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(text + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
