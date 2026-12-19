from pathlib import Path

import numpy as np
import pytest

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
