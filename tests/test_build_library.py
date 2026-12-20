import sqlite3
from pathlib import Path
from typing import Any

import pytest

from build_library import build_database, energy_level, energy_score
from library import Track
from vocabulary import load_vocabulary

VOC: dict[str, Any] = {
    "elements": {
        "terms": [
            {
                "name": "vocal samples",
                "definition": "Short voice fragments",
                "aliases": ["vocal sample", "vocal chops"],
            }
        ],
        "dropped": ["hi-hats"],
    }
}


def track(path: str) -> Track:
    return Track(path, "1", "A", "T", None, None, 120.0, "Am", 200.0, "2024-01-02")


def line(
    path: str, analysed_at: str, prompt_hash: str = "h", **astra: object
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "bpm_factor": 1,
        "energy": 3,
        "genres": [],
        "atmosphere": [],
        "movement": [],
        "elements": [],
        "description": "d",
    }
    return {
        "path": path,
        "analysed_at": analysed_at,
        "model": "m",
        "prompt_hash": prompt_hash,
        "usage": {"input_tokens": 10, "output_tokens": 5},
        "measures": {
            "bpm": 100.0,
            "key": "A minor",
            "camelot": "8A",
            "loudness_lufs": -10.0,
            "loudness_peak_lufs": -9.0,
            "loudness_break_lufs": -12.0,
            "low_peak_db": -20.0,
            "duration": 200.0,
        },
        "excerpts": [],
        "astra": {**body, **astra},
    }


def query(db: Path, sql: str) -> list[tuple[Any, ...]]:
    conn = sqlite3.connect(db)
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


def dump(db: Path) -> str:
    conn = sqlite3.connect(db)
    try:
        return "\n".join(conn.iterdump())
    finally:
        conn.close()


def test_latest_is_most_recent_then_highest_line(tmp_path: Path) -> None:
    db = tmp_path / "library.db"
    rows = [
        (1, line("a", "2026-12-19T10:00:00+01:00", "h1")),
        (2, line("a", "2026-12-19T11:00:00+01:00", "h2")),
        (3, line("a", "2026-12-19T11:00:00+01:00", "h1")),
        (4, line("b", "2026-12-19T10:00:00+00:00")),
        (5, line("b", "2026-12-19T10:30:00+01:00")),  # 09:30 UTC, older than line 4
    ]
    build_database(db, [track("a"), track("b")], rows, {})
    sql = "SELECT id FROM analyses WHERE latest = 1 ORDER BY id"
    assert query(db, sql) == [(3,), (4,)]


def test_unknown_path_is_skipped_with_warning(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "library.db"
    rows = [(1, line("zzz", "2026-12-19T10:00:00+01:00"))]
    build_database(db, [track("a")], rows, {})
    assert query(db, "SELECT count(*) FROM analyses") == [(0,)]
    assert "zzz" in capsys.readouterr().err


def test_bpm_factor_and_tags(tmp_path: Path) -> None:
    db = tmp_path / "library.db"
    rec = line(
        "a",
        "2026-12-19T10:00:00+01:00",
        bpm_factor=0.5,
        elements=[
            {"tag": "Vocal Chops", "intensity": 3},
            {"tag": "hi-hats", "intensity": 5},
        ],
    )
    build_database(db, [track("a")], [(1, rec)], load_vocabulary(VOC))
    assert query(db, "SELECT bpm, bpm_measured FROM analyses") == [(50.0, 100.0)]
    assert query(db, "SELECT category, tag, intensity FROM track_tags") == [
        ("elements", "vocal samples", 3)
    ]
    assert query(db, "SELECT name, status FROM tags ORDER BY id") == [
        ("vocal samples", "validated")
    ]


def test_validated_terms_inserted_without_tracks(tmp_path: Path) -> None:
    db = tmp_path / "library.db"
    build_database(db, [], [], load_vocabulary(VOC))
    assert query(db, "SELECT category, name, definition, status FROM tags") == [
        ("elements", "vocal samples", "Short voice fragments", "validated")
    ]


def test_candidates_get_ids_in_order_of_appearance(tmp_path: Path) -> None:
    db = tmp_path / "library.db"
    rows = [
        (
            1,
            line(
                "a",
                "2026-12-19T10:00:00+01:00",
                genres=[{"tag": "House", "intensity": 2}],
                elements=[{"tag": "Flute", "intensity": 4}],
            ),
        )
    ]
    build_database(db, [track("a")], rows, load_vocabulary(VOC))
    assert query(db, "SELECT id, category, name, status FROM tags ORDER BY id") == [
        (1, "elements", "vocal samples", "validated"),
        (2, "genres", "house", "candidate"),
        (3, "elements", "flute", "candidate"),
    ]


def test_rebuild_is_deterministic(tmp_path: Path) -> None:
    tracks = [track("a"), track("b")]
    rows = [
        (
            1,
            line(
                "a",
                "2026-12-19T10:00:00+01:00",
                genres=[{"tag": "House", "intensity": 2}],
                elements=[{"tag": "vocal chops", "intensity": 3}],
            ),
        ),
        (
            2,
            line(
                "b",
                "2026-12-19T11:00:00+01:00",
                atmosphere=[{"tag": "Warm", "intensity": 4}],
                elements=[{"tag": "Flute", "intensity": 1}],
            ),
        ),
    ]
    voc = load_vocabulary(VOC)
    build_database(tmp_path / "1.db", tracks, rows, voc)
    build_database(tmp_path / "2.db", tracks, rows, voc)
    assert dump(tmp_path / "1.db") == dump(tmp_path / "2.db")


def test_existing_db_is_replaced(tmp_path: Path) -> None:
    db = tmp_path / "library.db"
    db.write_text("garbage")
    build_database(db, [track("a")], [], {})
    assert query(db, "SELECT path FROM tracks") == [("a",)]
    assert not (tmp_path / "library.db.tmp").exists()


def test_energy_level_follows_the_bounds() -> None:
    levels = [energy_level(note) for note in range(1, 11)]
    assert levels == [1, 1, 1, 2, 2, 3, 4, 5, 5, 5]
    assert energy_level(6.49) == 3
    assert energy_level(6.5) == 4


def test_energy_score_moves_with_peak_loudness() -> None:
    assert energy_score(6, -8.7) == 6.0
    assert energy_score(6, -4.7) == 7.0
    assert energy_score(7, -12.7) == 6.0
