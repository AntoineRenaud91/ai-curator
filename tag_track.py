"""Tag one music track with the OpenAI Astra audio model for DJ curation.

Usage: uv run --env-file .env tag_track.py <audio_file>
"""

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


def base64_size(audio: Path) -> int:
    return 4 * -(-audio.stat().st_size // 3)


def prepare_audio(track: Path, workdir: Path) -> Path:
    """Return the file to send: the track itself, or an mp3 copy in workdir.

    A format the API accepts is still converted when it is too big for the data
    URL: a full-length WAV track is well over the limit.
    """
    if track.suffix.lower() in SENT_AS_IS and base64_size(track) <= MAX_BASE64_BYTES:
        return track
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        fail(f"ffmpeg is needed to convert {track.name}: brew install ffmpeg")
    mp3 = workdir / f"{track.stem}.mp3"
    result = subprocess.run(
        [ffmpeg, "-v", "error", "-nostdin", "-i", f"file:{track.resolve()}", "-vn"]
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
    track = check_input(sys.argv)
    with tempfile.TemporaryDirectory(prefix="astra-tagger-") as workdir:
        data_url = to_data_url(prepare_audio(track, Path(workdir)))
    text = json.dumps(analyse(data_url), indent=2, ensure_ascii=False)
    print(text)
    out = HERE / "out" / f"{track.stem}.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(text + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
