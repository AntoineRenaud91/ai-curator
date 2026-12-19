from pathlib import Path
from typing import Any

import numpy as np
import pytest

import tag_track
from tag_track import TrackError, check_input, window_loudness_lufs, window_low_db


def test_window_loudness_is_power_average() -> None:
    st = np.array([-10.0] * 10 + [-20.0] * 10)  # 2 s at 0.1 s
    assert window_loudness_lufs(st, 0.0, 1.0) == -10.0
    expected = round(10 * np.log10((0.1 + 0.01) / 2), 1)  # -12.6
    assert window_loudness_lufs(st, 0.0, 2.0) == expected


def test_window_low_db() -> None:
    low = np.concatenate([np.zeros(44100), np.full(44100, 0.1)]).astype(np.float32)
    assert window_low_db(low, 1.0, 1.0) == -20.0


def test_unsupported_extension_raises(tmp_path: Path) -> None:
    f = tmp_path / "x.txt"
    f.write_text("x")
    with pytest.raises(TrackError):
        check_input(f)


def test_missing_file_raises(tmp_path: Path) -> None:
    with pytest.raises(TrackError):
        check_input(tmp_path / "none.wav")


def test_analyse_track_returns_the_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    track = tmp_path / "x.wav"
    track.write_bytes(b"RIFF")
    astra: dict[str, Any] = {"bpm_factor": 1, "genres": [{"tag": "t", "intensity": 3}]}

    def measure(_track: Path) -> tuple[dict[str, Any], list[tuple[str, float]], float]:
        return {"bpm": 100.0, "duration": 200.0}, [("loudest section", 10.04)], 40.0

    def prepare(*_args: object) -> Path:
        return track

    def data_url(_audio: Path) -> str:
        return "data:"

    def ask(
        _content: object, _proposed: object
    ) -> tuple[dict[str, Any], dict[str, int]]:
        return astra, {"input_tokens": 1, "output_tokens": 2}

    monkeypatch.setattr(tag_track, "measure_track", measure)
    monkeypatch.setattr(tag_track, "prepare_audio", prepare)
    monkeypatch.setattr(tag_track, "to_data_url", data_url)
    monkeypatch.setattr(tag_track, "ask_astra", ask)
    record = tag_track.analyse_track(track)
    assert list(record) == [
        "analysed_at",
        "model",
        "prompt_hash",
        "usage",
        "measures",
        "excerpts",
        "astra",
    ]
    assert record["excerpts"] == [
        {"role": "loudest section", "start": 10.0, "end": 50.0}
    ]
    assert record["astra"] is astra
    assert tag_track.analyse_track(track, full=True)["excerpts"] == []
