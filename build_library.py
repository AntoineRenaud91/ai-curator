"""Rebuild library.db from rekordbox, analyses.jsonl and vocabulary.json.

Usage: uv run build_library.py [--library DIR] [--rekordbox-db FILE]
"""

import argparse
import json
import os
import sqlite3
import sys
from bisect import bisect_right
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, NoReturn

from library import (
    DEFAULT_REKORDBOX_DB,
    HERE,
    LibraryError,
    Track,
    load_env_file,
    read_analyses,
    read_rekordbox,
    resolve_library,
    warn,
)
from vocabulary import (
    CATEGORIES,
    CategoryRules,
    VocabularyError,
    load_vocabulary,
    resolve_tags,
)

# Lowest energy score of the levels 2, 3, 4 and 5.
ENERGY_BOUNDS = (3.5, 5.5, 6.5, 7.5)
# Peak loudness that leaves the note of Astra as it is: the median of the
# library. Each ENERGY_DB_PER_POINT above or below moves the score by one point.
ENERGY_REFERENCE_LUFS = -8.7
ENERGY_DB_PER_POINT = 4.0

SCHEMA = """
CREATE TABLE tracks (
  path TEXT PRIMARY KEY, rekordbox_id TEXT NOT NULL,
  artist TEXT, title TEXT, album TEXT, label TEXT,
  rekordbox_bpm REAL, rekordbox_key TEXT, duration REAL, added_on TEXT);
CREATE TABLE analyses (
  id INTEGER PRIMARY KEY, path TEXT NOT NULL REFERENCES tracks(path),
  analysed_at TEXT NOT NULL, model TEXT NOT NULL, prompt_hash TEXT NOT NULL,
  latest INTEGER NOT NULL,
  bpm REAL, bpm_measured REAL, key TEXT, camelot TEXT,
  loudness_lufs REAL, loudness_peak_lufs REAL, loudness_break_lufs REAL,
  low_peak_db REAL, energy_10 INTEGER NOT NULL, energy_score REAL NOT NULL,
  energy INTEGER NOT NULL,
  description TEXT,
  input_tokens INTEGER, output_tokens INTEGER);
CREATE TABLE tags (
  id INTEGER PRIMARY KEY, category TEXT NOT NULL, name TEXT NOT NULL,
  definition TEXT,
  status TEXT NOT NULL CHECK (status IN ('validated', 'candidate')),
  UNIQUE (category, name));
CREATE TABLE analysis_tags (
  analysis_id INTEGER NOT NULL REFERENCES analyses(id),
  tag_id INTEGER NOT NULL REFERENCES tags(id),
  intensity INTEGER NOT NULL, raw TEXT NOT NULL,
  PRIMARY KEY (analysis_id, tag_id));
CREATE VIEW track_tags AS
  SELECT a.path, t.category, t.name AS tag, at.intensity
  FROM analysis_tags at
  JOIN analyses a ON a.id = at.analysis_id AND a.latest = 1
  JOIN tags t ON t.id = at.tag_id;
"""


def moment(analysed_at: str) -> datetime:
    parsed = datetime.fromisoformat(analysed_at)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def latest_ids(rows: list[tuple[int, dict[str, Any]]]) -> set[int]:
    """The most recent analysis of each path; the highest line wins a tie."""
    best: dict[str, tuple[datetime, int]] = {}
    for number, record in rows:
        key = (moment(record["analysed_at"]), number)
        if record["path"] not in best or key > best[record["path"]]:
            best[record["path"]] = key
    return {number for _, number in best.values()}


def energy_score(energy_10: int, loudness_peak_lufs: float) -> float:
    """The note of Astra, raised for a track louder than the library's median
    in its loudest section and lowered for a quieter one."""
    shift = (loudness_peak_lufs - ENERGY_REFERENCE_LUFS) / ENERGY_DB_PER_POINT
    return round(energy_10 + shift, 2)


def energy_level(score: float) -> int:
    """Level 1 to 5 of an energy score. The bounds follow the notes Astra
    gives across the library, which gather between 5 and 8."""
    return bisect_right(ENERGY_BOUNDS, score) + 1


def write_database(
    conn: sqlite3.Connection,
    tracks: list[Track],
    rows: list[tuple[int, dict[str, Any]]],
    vocabulary: dict[str, CategoryRules],
) -> None:
    conn.executemany(
        "INSERT INTO tracks VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            (
                t.path,
                t.rekordbox_id,
                t.artist,
                t.title,
                t.album,
                t.label,
                t.bpm,
                t.key,
                t.length,
                t.added_on,
            )
            for t in tracks
        ],
    )
    tag_ids: dict[tuple[str, str], int] = {}

    def tag_id(category: str, name: str, definition: str | None, status: str) -> int:
        if (category, name) not in tag_ids:
            tag_ids[category, name] = len(tag_ids) + 1
            conn.execute(
                "INSERT INTO tags VALUES (?, ?, ?, ?, ?)",
                (tag_ids[category, name], category, name, definition, status),
            )
        return tag_ids[category, name]

    for category in CATEGORIES:
        if category in vocabulary:
            for term in vocabulary[category].terms:
                tag_id(category, term.name, term.definition, "validated")
    latest = latest_ids(rows)
    for number, record in rows:
        measures, astra, usage = record["measures"], record["astra"], record["usage"]
        energy_10: int = astra.get("energy_10", 2 * astra.get("energy", 0))
        score = energy_score(energy_10, measures["loudness_peak_lufs"])
        conn.execute(
            "INSERT INTO analyses VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,"
            " ?, ?, ?, ?, ?)",
            (
                number,
                record["path"],
                record["analysed_at"],
                record["model"],
                record["prompt_hash"],
                int(number in latest),
                round(measures["bpm"] * astra["bpm_factor"], 1),
                measures["bpm"],
                measures["key"],
                measures["camelot"],
                measures["loudness_lufs"],
                measures["loudness_peak_lufs"],
                measures.get("loudness_break_lufs"),
                measures.get("low_peak_db"),
                energy_10,
                score,
                energy_level(score),
                astra["description"],
                usage["input_tokens"],
                usage["output_tokens"],
            ),
        )
        for category in CATEGORIES:
            resolved = resolve_tags(astra[category], vocabulary.get(category))
            for name, (intensity, raw) in resolved.items():
                conn.execute(
                    "INSERT INTO analysis_tags VALUES (?, ?, ?, ?)",
                    (number, tag_id(category, name, None, "candidate"), intensity, raw),
                )


def build_database(
    target: Path,
    tracks: list[Track],
    analyses: list[tuple[int, dict[str, Any]]],
    vocabulary: dict[str, CategoryRules],
) -> None:
    """Write the database to a temporary file, then replace target with it."""
    known = {t.path for t in tracks}
    rows: list[tuple[int, dict[str, Any]]] = []
    for number, record in sorted(analyses, key=lambda row: row[0]):
        if record["path"] in known:
            rows.append((number, record))
        else:
            warn(f"line {number}: track not in rekordbox, ignored: {record['path']}")
    temporary = target.with_name(target.name + ".tmp")
    temporary.unlink(missing_ok=True)
    conn = sqlite3.connect(temporary)
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.executescript(SCHEMA)
        with conn:
            write_database(conn, tracks, rows, vocabulary)
    finally:
        conn.close()
    os.replace(temporary, target)


def fail(message: str) -> NoReturn:
    print(f"error: {message}", file=sys.stderr)
    sys.exit(1)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Rebuild library.db.")
    parser.add_argument("--library", type=Path, metavar="DIR")
    parser.add_argument("--rekordbox-db", type=Path, default=DEFAULT_REKORDBOX_DB)
    args = parser.parse_args(argv)
    load_env_file(HERE / ".env")
    try:
        library = resolve_library(args.library)
        tracks = read_rekordbox(args.rekordbox_db, library)
        analyses = read_analyses(library / "analyses.jsonl")
        vocabulary_file = HERE / "vocabulary.json"
        try:
            data = json.loads(vocabulary_file.read_text(encoding="utf-8"))
        except json.JSONDecodeError as error:
            raise VocabularyError(f"{vocabulary_file}: {error}") from error
        vocabulary = load_vocabulary(data)
        build_database(library / "library.db", tracks, analyses, vocabulary)
    except (LibraryError, VocabularyError) as error:
        fail(str(error))
    conn = sqlite3.connect(library / "library.db")
    try:
        (tag_count,) = conn.execute("SELECT count(*) FROM tags").fetchone()
        (validated,) = conn.execute(
            "SELECT count(*) FROM tags WHERE status = 'validated'"
        ).fetchone()
        (analysis_count,) = conn.execute("SELECT count(*) FROM analyses").fetchone()
    finally:
        conn.close()
    print(
        f"{len(tracks)} tracks, {analysis_count} analyses, {tag_count} tags"
        f" ({validated} validated, {tag_count - validated} candidate)"
    )


if __name__ == "__main__":
    main()
