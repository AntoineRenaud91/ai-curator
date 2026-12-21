import sqlite3
from pathlib import Path
from typing import Any

from build_library import build_database
from export_rekordbox import back_up, validated_tags, wanted_comments, wanted_tags
from library import Track
from vocabulary import load_vocabulary

VOC: dict[str, Any] = {
    "atmosphere": {"terms": [{"name": "organic"}, {"name": "dark"}]},
    "genres": {"terms": [{"name": "deep house"}]},
    "elements": {"terms": [{"name": "guitar"}, {"name": "brass"}, {"name": "pads"}]},
}


def record(path: str, energy_10: int, **astra: object) -> dict[str, Any]:
    body: dict[str, Any] = {
        "bpm_factor": 1,
        "energy_10": energy_10,
        "genres": [],
        "atmosphere": [],
        "movement": [],
        "elements": [],
        "description": "d",
    }
    return {
        "path": path,
        "analysed_at": "2026-12-19T10:00:00+01:00",
        "model": "m",
        "prompt_hash": "h",
        "usage": {"input_tokens": 10, "output_tokens": 5},
        "measures": {
            "bpm": 100.0,
            "key": "A minor",
            "camelot": "8A",
            "loudness_lufs": -10.0,
            "loudness_peak_lufs": -8.7,
        },
        "excerpts": [],
        "astra": {**body, **astra},
    }


def library(tmp_path: Path) -> sqlite3.Connection:
    tracks = [
        Track("a", "11", "A", "T", None, None, 120.0, "Am", 200.0, None),
        Track("b", "22", "A", "T", None, None, 120.0, "Am", 200.0, None),
    ]
    rows = [
        (
            1,
            record(
                "a",
                7,
                genres=[{"tag": "deep house", "intensity": 5}],
                atmosphere=[
                    {"tag": "organic", "intensity": 4},
                    {"tag": "dark", "intensity": 2},
                ],
                elements=[
                    {"tag": "guitar", "intensity": 5},
                    {"tag": "brass", "intensity": 4},
                    {"tag": "pads", "intensity": 4},
                ],
            ),
        )
    ]
    db = tmp_path / "library.db"
    build_database(db, tracks, rows, load_vocabulary(VOC))
    return sqlite3.connect(db)


def test_wanted_tags_keep_the_intense_tags_of_analysed_tracks(tmp_path: Path) -> None:
    conn = library(tmp_path)
    assert wanted_tags(conn, 4) == {
        "11": [
            ("Energy", "Energy 4"),
            ("Atmosphere", "Organic"),
            ("Elements", "Live Instruments"),
            ("Elements", "Pads"),
            ("Genre", "Deep House"),
        ]
    }
    assert ("Atmosphere", "Dark") in wanted_tags(conn, 2)["11"]


def test_wanted_comments_are_the_descriptions_of_analysed_tracks(
    tmp_path: Path,
) -> None:
    conn = library(tmp_path)
    assert set(wanted_comments(conn).values()) == {"d"}
    assert set(wanted_comments(conn)) == set(wanted_tags(conn, 4))


def test_validated_tags_are_the_vocabulary_terms(tmp_path: Path) -> None:
    assert validated_tags(library(tmp_path)) == {
        ("Atmosphere", "Organic"),
        ("Atmosphere", "Dark"),
        ("Genre", "Deep House"),
        ("Elements", "Live Instruments"),
        ("Elements", "Pads"),
    }


def test_back_up_copies_the_database_and_its_journals(tmp_path: Path) -> None:
    db = tmp_path / "master.db"
    db.write_text("data")
    (tmp_path / "master.db-wal").write_text("wal")
    (tmp_path / "other.txt").write_text("x")
    folder = back_up(db)
    assert sorted(file.name for file in folder.iterdir()) == [
        "master.db",
        "master.db-wal",
    ]
