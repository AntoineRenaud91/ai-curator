import random
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest

from library import Track, read_analyses
from tag_library import main, run_batch, select_tracks


def make_track(path: str, length: float = 200.0) -> Track:
    return Track(path, "1", None, None, None, None, None, None, length, None)


def make_library(tmp_path: Path, *names: str) -> Path:
    lib = tmp_path / "lib"
    lib.mkdir()
    for name in names:
        (lib / name).write_bytes(b"")
    return lib


def analysis(path: str, model: str = "m", prompt_hash: str = "h") -> tuple[int, Any]:
    return 1, {"path": path, "model": model, "prompt_hash": prompt_hash}


def test_select_count_draws_unanalysed_eligible_tracks(tmp_path: Path) -> None:
    lib = make_library(tmp_path, "a", "b", "c", "d")
    tracks = [
        make_track("a"),
        make_track("b"),
        make_track("c"),
        make_track("d", 1300.0),
        make_track("e"),
    ]
    analyses = [analysis("a"), analysis("b", prompt_hash="other")]
    sel = select_tracks(tracks, analyses, lib, 10, 0, 0, "m", "h", random.Random(0))
    assert sorted(t.path for t in sel.to_analyse) == ["b", "c"]
    assert dict(sel.skipped) == {
        "d": "longer than 20 min (1300 s)",
        "e": "audio file not found",
    }


def test_select_repeat_draws_analysed_tracks(tmp_path: Path) -> None:
    lib = make_library(tmp_path, "a", "b")
    tracks = [make_track("a"), make_track("b")]
    done = [analysis("a")]
    sel = select_tracks(tracks, done, lib, 0, 5, 0, "m", "h", random.Random(0))
    assert [t.path for t in sel.to_analyse] == ["a"]


def test_select_count_is_capped(tmp_path: Path) -> None:
    lib = make_library(tmp_path, "a", "b", "c")
    tracks = [make_track(name) for name in "abc"]
    sel = select_tracks(tracks, [], lib, 1, 0, 0, "m", "h", random.Random(0))
    assert len(sel.to_analyse) == 1


def test_select_outdated_draws_tracks_of_another_prompt(tmp_path: Path) -> None:
    lib = make_library(tmp_path, "a", "b", "c")
    tracks = [make_track(name) for name in "abc"]
    analyses = [analysis("a"), analysis("b", prompt_hash="other")]
    sel = select_tracks(tracks, analyses, lib, 0, 0, 5, "m", "h", random.Random(0))
    assert [t.path for t in sel.to_analyse] == ["b"]


def test_run_batch_appends_successes_and_counts_failures(tmp_path: Path) -> None:
    lib = make_library(tmp_path)
    jsonl = lib / "analyses.jsonl"

    def fake(p: Path) -> dict[str, Any]:
        if p.name == "bad":
            raise ValueError("boom")
        return {"analysed_at": "2026-12-19T10:00:00+01:00"}

    with ThreadPoolExecutor(2) as ex:
        s = run_batch([make_track("ok"), make_track("bad")], lib, jsonl, fake, ex)
    assert s.analysed == 1
    assert s.failed == [("bad", "ValueError: boom")]
    assert read_analyses(jsonl) == [
        (1, {"path": "ok", "analysed_at": "2026-12-19T10:00:00+01:00"})
    ]


def test_main_stops_on_partial_last_line(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    lib = make_library(tmp_path)
    (lib / "analyses.jsonl").write_text('{"path": "a"}\n{"pa', encoding="utf-8")
    monkeypatch.setenv("OPENAI_API_KEY", "x")
    db = tmp_path / "master.db"
    argv = ["--count", "1", "--library", str(lib), "--rekordbox-db", str(db)]
    with pytest.raises(SystemExit) as e:
        main(argv)
    assert e.value.code == 1
    assert "line 2" in capsys.readouterr().err
