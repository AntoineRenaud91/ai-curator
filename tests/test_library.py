from pathlib import Path

import pytest

from library import (
    LibraryError,
    Track,
    ends_with_partial_line,
    prompt_hash,
    read_analyses,
    tracks_from_rows,
)


def test_read_analyses_ignores_truncated_last_line(tmp_path: Path) -> None:
    f = tmp_path / "analyses.jsonl"
    f.write_text('{"path": "a"}\n{"path": "b"}\n{"path": "c", "astr', encoding="utf-8")
    assert read_analyses(f) == [(1, {"path": "a"}), (2, {"path": "b"})]


def test_read_analyses_rejects_invalid_middle_line(tmp_path: Path) -> None:
    f = tmp_path / "analyses.jsonl"
    f.write_text('{"path": "a"}\nnot json\n{"path": "c"}\n', encoding="utf-8")
    with pytest.raises(LibraryError, match="line 2"):
        read_analyses(f)


def test_read_analyses_missing_file_is_empty(tmp_path: Path) -> None:
    assert read_analyses(tmp_path / "none.jsonl") == []


def test_ends_with_partial_line(tmp_path: Path) -> None:
    f = tmp_path / "analyses.jsonl"
    assert ends_with_partial_line(f) is None
    f.write_text('{"path": "a"}\n', encoding="utf-8")
    assert ends_with_partial_line(f) is None
    f.write_text('{"path": "a"}\n{"path": "b"}', encoding="utf-8")
    assert ends_with_partial_line(f) == 2
    f.write_text('{"path": "a"}\n{"pa', encoding="utf-8")
    assert ends_with_partial_line(f) == 2


def test_prompt_hash_is_12_hex() -> None:
    h = prompt_hash()
    assert len(h) == 12 and int(h, 16) >= 0


def test_tracks_from_rows(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    lib = tmp_path / "lib"
    row = dict(
        ID="7",
        FolderPath=str(lib / "aiff/A - B.aiff"),
        ArtistName="A",
        Title="B",
        AlbumName=None,
        LabelName="L",
        BPM=12050,
        KeyName="Am",
        Length=226,
        StockDate="2024-01-02",
    )
    outside = dict(row, ID="8", FolderPath="/elsewhere/x.mp3")
    dup = dict(row, ID="9")
    tracks = tracks_from_rows([dup, row, outside], lib)
    assert tracks == [
        Track(
            "aiff/A - B.aiff",
            "7",
            "A",
            "B",
            None,
            "L",
            120.5,
            "Am",
            226.0,
            "2024-01-02",
        )
    ]
    err = capsys.readouterr().err
    assert "/elsewhere/x.mp3" in err and "aiff/A - B.aiff" in err


def test_line_separator_inside_a_record_is_not_a_line_break(tmp_path: Path) -> None:
    f = tmp_path / "analyses.jsonl"
    f.write_text('{"d": "x\u2028y"}\n{"d": "z\u2029"}\n', encoding="utf-8")
    assert read_analyses(f) == [(1, {"d": "x\u2028y"}), (2, {"d": "z\u2029"})]
    assert ends_with_partial_line(f) is None
