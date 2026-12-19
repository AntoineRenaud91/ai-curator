"""Shared by tag_track.py, tag_library.py and build_library.py: configuration,
rekordbox read, analyses.jsonl read, prompt hash."""

import hashlib
import json
import os
import sys
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

HERE = Path(__file__).resolve().parent
DEFAULT_REKORDBOX_DB = Path.home() / "Library" / "Pioneer" / "rekordbox" / "master.db"
# The API accepts 20 minutes of audio at most.
MAX_LENGTH = 1200


class LibraryError(Exception):
    """A fatal input problem; the CLIs print it and exit 1."""


@dataclass(frozen=True)
class Track:
    path: str
    rekordbox_id: str
    artist: str | None
    title: str | None
    album: str | None
    label: str | None
    bpm: float | None
    key: str | None
    length: float | None
    added_on: str | None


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


def warn(message: str) -> None:
    print(f"warning: {message}", file=sys.stderr)


def current_model() -> str:
    return os.environ.get("ASTRA_MODEL") or "gpt-6.3-astra"


def prompt_hash() -> str:
    digest = hashlib.sha256()
    digest.update((HERE / "prompt.md").read_bytes())
    digest.update((HERE / "schema.json").read_bytes())
    return digest.hexdigest()[:12]


def resolve_library(option: Path | None) -> Path:
    library = option or (
        Path(os.environ["ASTRA_LIBRARY"]) if os.environ.get("ASTRA_LIBRARY") else None
    )
    if library is None:
        raise LibraryError(
            "library folder not set: use --library or ASTRA_LIBRARY in .env"
        )
    if not library.is_dir():
        raise LibraryError(f"library folder not found: {library}")
    return library


def _optional_float(value: float | str | None) -> float | None:
    return None if value is None else float(value)


def _optional_text(value: object) -> str | None:
    return None if value is None else str(value)


def tracks_from_rows(rows: Iterable[Mapping[str, Any]], library: Path) -> list[Track]:
    """Build tracks from rekordbox rows; the smallest ID wins for a repeated path."""
    kept: dict[str, Track] = {}
    for row in rows:
        folder_path = str(row["FolderPath"])
        try:
            path = Path(folder_path).relative_to(library).as_posix()
        except ValueError:
            warn(f"track outside the library, ignored: {folder_path}")
            continue
        bpm = _optional_float(row["BPM"])
        track = Track(
            path=path,
            rekordbox_id=str(row["ID"]),
            artist=_optional_text(row["ArtistName"]),
            title=_optional_text(row["Title"]),
            album=_optional_text(row["AlbumName"]),
            label=_optional_text(row["LabelName"]),
            bpm=None if bpm is None else bpm / 100,
            key=_optional_text(row["KeyName"]),
            length=_optional_float(row["Length"]),
            added_on=_optional_text(row["StockDate"]),
        )
        previous = kept.get(path)
        if previous is None:
            kept[path] = track
            continue
        warn(f"two rekordbox rows for {path}, keeping the smallest ID")
        if int(track.rekordbox_id) < int(previous.rekordbox_id):
            kept[path] = track
    return [kept[path] for path in sorted(kept)]


def read_rekordbox(db: Path, library: Path) -> list[Track]:
    """Read the tracks of a rekordbox database; it is never written."""
    if not db.is_file():
        raise LibraryError(f"rekordbox database not found: {db}")
    from pyrekordbox.masterdb import MasterDatabase  # pyright: ignore[reportMissingTypeStubs]

    master: Any = MasterDatabase(path=db)  # pyright: ignore[reportUnknownVariableType]
    try:
        rows: list[dict[str, Any]] = []
        for content in cast("Iterable[Any]", master.get_content()):
            if content.rb_local_deleted:
                continue
            rows.append(
                {
                    key: getattr(content, key)
                    for key in (
                        "ID",
                        "FolderPath",
                        "ArtistName",
                        "Title",
                        "AlbumName",
                        "LabelName",
                        "BPM",
                        "KeyName",
                        "Length",
                        "StockDate",
                    )
                }
            )
    finally:
        master.close()
    return tracks_from_rows(rows, library)


def read_analyses(jsonl: Path) -> list[tuple[int, dict[str, Any]]]:
    """Return (1-based line number, object); an invalid last line is ignored."""
    if not jsonl.is_file():
        return []
    lines = jsonl.read_text(encoding="utf-8").split("\n")
    last = max((n for n, text in enumerate(lines, 1) if text.strip()), default=0)
    found: list[tuple[int, dict[str, Any]]] = []
    for number, text in enumerate(lines, 1):
        if not text.strip():
            continue
        try:
            found.append((number, json.loads(text)))
        except json.JSONDecodeError:
            if number != last:
                raise LibraryError(
                    f"{jsonl}: line {number} is not valid JSON"
                ) from None
    return found


def ends_with_partial_line(jsonl: Path) -> int | None:
    """Line number of a last line that is invalid JSON or lacks its newline."""
    if not jsonl.is_file():
        return None
    raw = jsonl.read_bytes()
    lines = raw.decode("utf-8").split("\n")
    if raw.endswith(b"\n"):
        lines.pop()
    if not lines or not lines[-1].strip():
        return None
    if not raw.endswith(b"\n"):
        return len(lines)
    try:
        json.loads(lines[-1])
    except json.JSONDecodeError:
        return len(lines)
    return None
