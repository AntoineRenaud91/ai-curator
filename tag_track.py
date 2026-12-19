"""Tag one music track with the OpenAI Astra audio model for DJ curation.

Usage: uv run tag_track.py <audio_file> [--full | --clip N [--start S]]
"""

import argparse
import base64
import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Generator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, NoReturn

import essentia
import essentia.standard as es
import numpy as np
import openai
from numpy.typing import NDArray
from openai.types.responses import ResponseUserInputContentParam

from library import HERE, current_model, load_env_file, prompt_hash
from vocabulary import load_vocabulary, prompt_section

SENT_AS_IS = {
    ".wav": "audio/wav",
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".ogg": "audio/ogg",
    ".webm": "audio/webm",
}
CONVERTED = (".flac", ".aif", ".aiff")
MAX_BASE64_BYTES = 50 * 1024 * 1024
LOG_FILE = HERE / "logs" / "tag_track.log"
# Camelot wheel numbers; essentia may spell a key with a sharp or a flat.
CAMELOT_MINOR = {
    "G#": 1, "Ab": 1, "D#": 2, "Eb": 2, "A#": 3, "Bb": 3, "F": 4, "C": 5,
    "G": 6, "D": 7, "A": 8, "E": 9, "B": 10, "F#": 11, "Gb": 11, "C#": 12,
    "Db": 12,
}  # fmt: skip
CAMELOT_MAJOR = {
    "B": 1, "F#": 2, "Gb": 2, "C#": 3, "Db": 3, "G#": 4, "Ab": 4, "D#": 5,
    "Eb": 5, "A#": 6, "Bb": 6, "F": 7, "C": 8, "G": 9, "D": 10, "A": 11,
    "E": 12,
}  # fmt: skip
EXCERPT_BARS = 16
PEAK_LOUDNESS_BARS = 8
# Tracks shorter than this get two excerpts (loudest, quietest), longer ones a
# third, typical one.
THIRD_EXCERPT_FROM = 300
log = logging.getLogger("tag_track")


class TrackError(Exception):
    """A failure inside the analysis of one track."""


def fail(message: str) -> NoReturn:
    print(f"error: {message}", file=sys.stderr)
    sys.exit(1)


def setup_logging() -> None:
    LOG_FILE.parent.mkdir(exist_ok=True)
    log.setLevel(logging.INFO)
    to_file = logging.FileHandler(LOG_FILE, encoding="utf-8")
    to_file.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
    log.addHandler(to_file)
    log.addHandler(logging.StreamHandler(sys.stderr))


@contextmanager
def step(track: Path, name: str) -> Generator[None]:
    started = time.perf_counter()
    yield
    log.info("%s | %s | %.2f s", track.name, name, time.perf_counter() - started)


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Tag a music track with Astra.")
    parser.add_argument("track", type=Path, help="audio file to analyse")
    parser.add_argument(
        "--full",
        action="store_true",
        help="send the whole track instead of the automatic excerpts",
    )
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
    if args.full and args.clip is not None:
        parser.error("--full and --clip cannot be used together")
    if args.clip is not None and args.clip <= 0:
        parser.error("--clip must be greater than 0")
    if args.start is not None and (args.clip is None or args.start < 0):
        parser.error("--start needs --clip and must be 0 or more")
    return args


def check_input(track: Path) -> Path:
    if not track.is_file():
        raise TrackError(f"file not found: {track}")
    if track.suffix.lower() not in (*SENT_AS_IS, *CONVERTED):
        accepted = ", ".join((*SENT_AS_IS, *CONVERTED))
        raise TrackError(
            f"unsupported extension {track.suffix!r}; accepted: {accepted}"
        )
    return track


def base64_size(audio: Path) -> int:
    return 4 * -(-audio.stat().st_size // 3)


def duration(track: Path) -> float:
    ffprobe = shutil.which("ffprobe")
    if ffprobe is None:
        raise TrackError(
            "ffprobe is needed to find the middle of the track: brew install ffmpeg"
        )
    result = subprocess.run(
        [ffprobe, "-v", "error", "-show_entries", "format=duration"]
        + ["-of", "csv=p=0", f"file:{track.resolve()}"],
        capture_output=True,
        text=True,
    )
    try:
        return float(result.stdout.strip())
    except ValueError:
        raise TrackError(
            f"ffprobe could not read the duration of {track}:\n{result.stderr.strip()}"
        ) from None


def zscore(values: NDArray[np.float64]) -> NDArray[np.float64]:
    return (values - values.mean()) / (values.std() + 1e-9)


def window_loudness_lufs(
    short_term: NDArray[np.float64], start: float, length: float
) -> float:
    """Loudness of a window, averaged as power; short-term values come every 0.1 s."""
    first, last = round(start * 10), round((start + length) * 10)
    power = np.mean(np.power(10, short_term[first:last] / 10))
    return round(float(10 * np.log10(power)), 1)


def window_low_db(
    low: NDArray[np.float32], start: float, length: float, rate: int = 44100
) -> float:
    """Power below 150 Hz over a window, in dB."""
    first, last = round(start * rate), round((start + length) * rate)
    power = np.mean(np.square(low[first:last], dtype=np.float64))
    return round(float(10 * np.log10(power + 1e-12)), 1)


def pick_excerpts(
    intensity: NDArray[np.float64], length: int, beats: NDArray[np.float32]
) -> list[tuple[str, float]]:
    """Pick the loudest, the quietest and, for long tracks, a typical window.

    intensity holds one value per second. Windows are searched away from the
    intro and outro, which are quiet in almost every DJ track, never overlap,
    and start on the nearest beat.
    """
    seconds = len(intensity)
    window = np.convolve(intensity, np.ones(length) / length, mode="valid")
    first, last = int(0.1 * seconds), int(0.9 * seconds) - length
    inner = range(first, max(first, last) + 1)
    loudest = max(inner, key=lambda t: window[t])
    picks = [("loudest section", loudest)]
    middle = [
        t
        for t in range(int(0.2 * seconds), max(0, int(0.8 * seconds) - length) + 1)
        if abs(t - loudest) >= length
    ]
    if middle:
        picks.append(("quietest section", min(middle, key=lambda t: window[t])))
    typical = np.median(window)
    rest = [t for t in inner if all(abs(t - p) >= length for _, p in picks)]
    if seconds >= THIRD_EXCERPT_FROM and rest:
        picks.append(
            ("typical section", min(rest, key=lambda t: abs(window[t] - typical)))
        )
    snapped = [(role, float(beats[np.abs(beats - t).argmin()])) for role, t in picks]
    return sorted(snapped, key=lambda pick: pick[1])


def measure_track(track: Path) -> tuple[dict[str, Any], list[tuple[str, float]], float]:
    """Measure the whole track locally and deterministically.

    Returns the measures (tempo, key, integrated loudness, loudness of the
    loudest 8 bars, loudness of the quietest excerpt, bass power of the loudest
    excerpt, duration), the excerpts to send (role, start in seconds) and their
    length.
    The "edma" key profile is tuned for electronic dance music. Intensity mixes
    short-term loudness and the energy below 150 Hz, so a break without kick or
    bass scores low even when pads stay loud.
    """
    essentia.log.infoActive = False
    essentia.log.warningActive = False
    path = str(track.resolve())
    try:
        mono = es.MonoLoader(filename=path, sampleRate=44100)()
        stereo, rate, *_ = es.AudioLoader(filename=path)()
    except RuntimeError as error:
        raise TrackError(f"essentia could not read {track}: {error}") from error
    bpm, beats, *_ = es.RhythmExtractor2013(method="multifeature")(mono)
    key, scale, _ = es.KeyExtractor(profileType="edma")(mono)
    wheel = CAMELOT_MINOR if scale == "minor" else CAMELOT_MAJOR
    camelot = f"{wheel[key]}{'A' if scale == 'minor' else 'B'}"
    _, short_term, integrated, _ = es.LoudnessEBUR128(sampleRate=rate, hopSize=0.1)(
        stereo
    )
    short = np.asarray(short_term, dtype=np.float64)
    loudness = short
    # Loudness is averaged as power, not in dB, as EBU R128 does; short-term
    # values come every 0.1 s.
    power = np.power(10, loudness / 10)
    peak_window = round(PEAK_LOUDNESS_BARS * 4 * 60 / bpm * 10)
    peak_power = np.convolve(
        power, np.ones(peak_window) / peak_window, mode="valid"
    ).max()
    seconds = len(loudness) // 10
    loudness = loudness[: seconds * 10].reshape(seconds, 10).mean(axis=1)
    low = es.LowPass(cutoffFrequency=150, sampleRate=44100)(mono)
    seconds = min(seconds, len(low) // 44100)
    low_power = np.mean(
        np.square(low[: seconds * 44100].reshape(seconds, 44100), dtype=np.float64),
        axis=1,
    )
    intensity = zscore(loudness[:seconds]) + zscore(10 * np.log10(low_power + 1e-12))
    length = round(EXCERPT_BARS * 4 * 60 / bpm)
    excerpts = pick_excerpts(intensity, length, beats)
    starts = dict(excerpts)
    break_start = starts.get("quietest section")
    measures = {
        "bpm": round(bpm, 1),
        "key": f"{key} {scale}",
        "camelot": camelot,
        "loudness_lufs": round(integrated, 1),
        "loudness_peak_lufs": round(float(10 * np.log10(peak_power)), 1),
        "loudness_break_lufs": None
        if break_start is None
        else window_loudness_lufs(short, break_start, length),
        "low_peak_db": window_low_db(low, starts["loudest section"], length),
        "duration": round(len(mono) / 44100, 1),
    }
    return measures, excerpts, length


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
        raise TrackError(
            f"ffmpeg is needed to convert {track.name}: brew install ffmpeg"
        )
    excerpt: list[str] = []
    if clip is not None:
        if start is None:
            start = max(0.0, (duration(track) - clip) / 2)
        excerpt = ["-ss", f"{start:g}", "-t", f"{clip:g}"]
    mp3 = workdir / f"{track.stem}-{start or 0:.0f}.mp3"
    result = subprocess.run(
        [ffmpeg, "-v", "error", "-nostdin", *excerpt]
        + ["-i", f"file:{track.resolve()}", "-vn"]
        + ["-codec:a", "libmp3lame", "-b:a", "192k", str(mp3)],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise TrackError(f"ffmpeg could not convert {track}:\n{result.stderr.strip()}")
    return mp3


def to_data_url(audio: Path) -> str:
    size = base64_size(audio)
    if size > MAX_BASE64_BYTES:
        mib = size / 1024 / 1024
        raise TrackError(
            f"{audio.name} is {mib:.1f} MiB once base64-encoded; the limit is 50 MiB"
        )
    encoded = base64.b64encode(audio.read_bytes()).decode("ascii")
    return f"data:{SENT_AS_IS[audio.suffix.lower()]};base64,{encoded}"


def instructions(proposed: dict[str, list[str]]) -> str:
    """prompt.md followed by the known terms: those of vocabulary.json, then
    the ones Astra proposed in earlier analyses."""
    vocabulary = load_vocabulary(json.loads((HERE / "vocabulary.json").read_text()))
    prompt = (HERE / "prompt.md").read_text(encoding="utf-8")
    return f"{prompt}\n{prompt_section(vocabulary, proposed)}"


def ask_astra(
    content: list[ResponseUserInputContentParam],
    proposed: dict[str, list[str]],
) -> tuple[dict[str, Any], dict[str, int]]:
    """Send the audio to Astra; return its JSON unchanged and the token usage."""
    client = openai.OpenAI(max_retries=0)
    try:
        response = client.responses.create(
            model=current_model(),
            instructions=instructions(proposed),
            input=[
                {
                    "role": "user",
                    "content": content,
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
        raise TrackError(f"OpenAI API error: {error}") from error
    if not response.output_text:
        raise TrackError(
            f"Astra returned no answer (status {response.status},"
            f" incomplete: {response.incomplete_details})"
        )
    try:
        analysis: dict[str, Any] = json.loads(response.output_text)
    except json.JSONDecodeError:
        raise TrackError(
            f"the model answer is not valid JSON:\n{response.output_text}"
        ) from None
    usage = response.usage
    return analysis, {
        "input_tokens": usage.input_tokens if usage else 0,
        "output_tokens": usage.output_tokens if usage else 0,
    }


def clock(seconds: float) -> str:
    return f"{int(seconds) // 60}:{int(seconds) % 60:02d}"


def analyse_track(
    track: Path,
    full: bool = False,
    clip: float | None = None,
    start: float | None = None,
    proposed: dict[str, list[str]] | None = None,
) -> dict[str, Any]:
    """Analyse one track: local measures, then Astra. Raises TrackError.

    `proposed` lists, by category, the terms to send besides vocabulary.json.
    """
    check_input(track)
    with step(track, "total"):
        with step(track, "measure"):
            measures, excerpts, length = measure_track(track)
        tempo = f"Measured tempo: {measures['bpm']} BPM."
        content: list[ResponseUserInputContentParam] = []
        with tempfile.TemporaryDirectory(prefix="astra-tagger-") as workdir:
            with step(track, "prepare audio"):
                if full:
                    audios = [prepare_audio(track, Path(workdir))]
                    labels = [f"{tempo} You hear the whole track."]
                elif clip is not None:
                    audios = [prepare_audio(track, Path(workdir), clip, start)]
                    labels = [f"{tempo} You hear a {clip:g} s excerpt."]
                else:
                    audios = [
                        prepare_audio(track, Path(workdir), length, begin)
                        for _, begin in excerpts
                    ]
                    labels = [
                        f"Excerpt {number}: {role}, {clock(begin)}"
                        f"-{clock(begin + length)}."
                        for number, (role, begin) in enumerate(excerpts, 1)
                    ]
                    content.append(
                        {
                            "type": "input_text",
                            "text": f"{tempo} You hear {len(excerpts)} excerpts"
                            f" of a {clock(measures['duration'])} track.",
                        }
                    )
            with step(track, "encode"):
                for label, audio in zip(labels, audios, strict=True):
                    content.append({"type": "input_text", "text": label})
                    content.append(
                        {"type": "input_audio", "audio_url": to_data_url(audio)}
                    )
        with step(track, "astra"):
            astra, usage = ask_astra(content, proposed or {})
    return {
        "analysed_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "model": current_model(),
        "prompt_hash": prompt_hash(),
        "usage": usage,
        "measures": measures,
        "excerpts": []
        if full or clip is not None
        else [
            {
                "role": role,
                "start": round(begin, 1),
                "end": round(begin + length, 1),
            }
            for role, begin in excerpts
        ],
        "astra": astra,
    }


def main() -> None:
    args = parse_args(sys.argv[1:])
    load_env_file(HERE / ".env")
    if not os.environ.get("OPENAI_API_KEY"):
        fail("OPENAI_API_KEY is not set (copy .env.example to .env and fill it in)")
    setup_logging()
    try:
        record = analyse_track(args.track, args.full, args.clip, args.start)
    except TrackError as error:
        fail(str(error))
    print(json.dumps(record, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
