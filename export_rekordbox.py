"""Write the tags of library.db into rekordbox as My Tags, and the
descriptions as track comments.

Usage: uv run export_rekordbox.py [--min-intensity N] [--library DIR]
       [--rekordbox-db FILE]
"""

import argparse
import shutil
import sqlite3
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, NoReturn
from uuid import uuid4

from library import (
    DEFAULT_REKORDBOX_DB,
    HERE,
    LibraryError,
    load_env_file,
    resolve_library,
)

# rekordbox name of each category of library.db.
CATEGORIES = {
    "genres": "Genre",
    "atmosphere": "Atmosphere",
    "movement": "Movement",
    "elements": "Elements",
}
ENERGY = "Energy"
# Played instruments: rekordbox shows them as one tag, library.db keeps each.
LIVE_INSTRUMENTS = "live instruments"
PLAYED = {
    LIVE_INSTRUMENTS,
    "guitar",
    "piano",
    "strings",
    "plucked strings",
    "brass",
    "woodwinds",
}


def display(category: str, term: str) -> tuple[str, str]:
    """(category, tag) as rekordbox shows a term of library.db."""
    if category == "elements" and term in PLAYED:
        term = LIVE_INSTRUMENTS
    return CATEGORIES[category], term.title()


def wanted_tags(
    conn: sqlite3.Connection, min_intensity: int
) -> dict[str, list[tuple[str, str]]]:
    """rekordbox track ID -> (category, tag) to set, for every track whose
    latest analysis is in library.db: its energy level, then its tags of at
    least `min_intensity`. The played instruments become one tag."""
    wanted: dict[str, list[tuple[str, str]]] = {}
    for rekordbox_id, energy in conn.execute(
        "SELECT t.rekordbox_id, a.energy FROM analyses a"
        " JOIN tracks t ON t.path = a.path WHERE a.latest = 1"
    ):
        wanted[rekordbox_id] = [(ENERGY, f"{ENERGY} {energy}")]
    for rekordbox_id, category, tag in conn.execute(
        "SELECT t.rekordbox_id, tt.category, tt.tag FROM track_tags tt"
        " JOIN tracks t ON t.path = tt.path WHERE tt.intensity >= ?"
        " ORDER BY tt.category, tt.intensity DESC, tt.tag",
        (min_intensity,),
    ):
        entry = display(category, tag)
        if entry not in wanted[rekordbox_id]:
            wanted[rekordbox_id].append(entry)
    return wanted


def wanted_comments(conn: sqlite3.Connection) -> dict[str, str]:
    """rekordbox track ID -> description of its latest analysis."""
    return dict(
        conn.execute(
            "SELECT t.rekordbox_id, a.description FROM analyses a"
            " JOIN tracks t ON t.path = a.path WHERE a.latest = 1"
        )
    )


def validated_tags(conn: sqlite3.Connection) -> set[tuple[str, str]]:
    """(category, tag) of every term of the vocabulary, as rekordbox shows it."""
    return {
        display(category, name)
        for category, name in conn.execute(
            "SELECT category, name FROM tags WHERE status = 'validated'"
        )
    }


def rekordbox_is_running() -> bool:
    found = subprocess.run(
        ["pgrep", "-i", "rekordbox"], capture_output=True, check=False
    )
    return found.returncode == 0


def back_up(db: Path) -> Path:
    """Copy the database and its journal files next to it; return the folder."""
    stamp = datetime.now().strftime("%Y-%m-%d-%H%M%S")
    folder = db.parent / f"backup-{stamp}-before-export"
    folder.mkdir()
    for file in db.parent.glob(f"{db.name}*"):
        if file.is_file():
            shutil.copy2(file, folder / file.name)
    return folder


def write_tags(
    db: Path,
    wanted: dict[str, list[tuple[str, str]]],
    keep: set[tuple[str, str]],
    comments: dict[str, str],
) -> tuple[int, int, int]:
    """Replace the tags of the wanted tracks in the managed categories and
    their comment by the one `comments` gives, then
    delete the tags of those categories that no track uses and `keep` does not
    name. Return the numbers of tracks tagged, links written and tags deleted."""
    from pyrekordbox.masterdb import (  # pyright: ignore[reportMissingTypeStubs]
        MasterDatabase,
        models,  # pyright: ignore[reportUnknownVariableType]
    )

    master: Any = MasterDatabase(path=db)  # pyright: ignore[reportUnknownVariableType]
    my_tag: Any = models.DjmdMyTag
    song_tag: Any = models.DjmdSongMyTag

    def children(parent_id: str) -> list[Any]:
        return master.query(my_tag).filter_by(ParentID=parent_id).all()

    def category(name: str) -> str:
        found = master.query(my_tag).filter_by(ParentID="root", Name=name).one_or_none()
        if found is not None:
            return str(found.ID)
        roots = children("root")
        new_id = str(max([int(root.ID) for root in roots], default=0) + 1)
        created = my_tag.create(
            ID=new_id,
            Seq=max([root.Seq for root in roots], default=0) + 1,
            Name=name,
            Attribute=1,
            ParentID="root",
            UUID=new_id,
        )
        master.add(created)
        master.flush()
        return new_id

    def tag(parent_id: str, name: str) -> str:
        found = (
            master.query(my_tag).filter_by(ParentID=parent_id, Name=name).one_or_none()
        )
        if found is not None:
            return str(found.ID)
        new_id = str(master.generate_unused_id(my_tag, is_28_bit=False))
        created = my_tag.create(
            ID=new_id,
            Seq=max([child.Seq for child in children(parent_id)], default=0) + 1,
            Name=name,
            Attribute=0,
            ParentID=parent_id,
            UUID=str(uuid4()),
        )
        master.add(created)
        master.flush()
        return new_id

    try:
        categories = {name: category(name) for name in (*CATEGORIES.values(), ENERGY)}
        managed = set(categories.values())
        tracks = links = 0
        for rekordbox_id, tags in wanted.items():
            track = master.get_content(ID=rekordbox_id)
            if track is None:
                continue
            for link in list(track.MyTags):
                if link.MyTag.ParentID in managed:
                    master.delete(link)
            master.flush()
            for category_name, tag_name in dict.fromkeys(tags):
                master.add(
                    song_tag.create(
                        ID=str(uuid4()),
                        MyTagID=tag(categories[category_name], tag_name),
                        ContentID=track.ID,
                        UUID=str(uuid4()),
                    )
                )
                links += 1
            if rekordbox_id in comments:
                track.Commnt = comments[rekordbox_id]
            tracks += 1
        master.flush()
        deleted = 0
        for name in CATEGORIES.values():
            parent_id = categories[name]
            for child in children(parent_id):
                used = master.query(song_tag).filter_by(MyTagID=child.ID).count()
                if not used and (name, child.Name) not in keep:
                    master.delete(child)
                    deleted += 1
            master.flush()
            remaining = sorted(children(parent_id), key=lambda child: child.Seq)
            for seq, child in enumerate(remaining, start=1):
                child.Seq = seq
        master.commit()
    finally:
        master.close()
    return tracks, links, deleted


def fail(message: str) -> NoReturn:
    print(f"error: {message}", file=sys.stderr)
    sys.exit(1)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--min-intensity", type=int, default=4, metavar="N")
    parser.add_argument("--library", type=Path, metavar="DIR")
    parser.add_argument("--rekordbox-db", type=Path, default=DEFAULT_REKORDBOX_DB)
    args = parser.parse_args(argv)
    if not 1 <= args.min_intensity <= 5:
        parser.error("--min-intensity must be between 1 and 5")
    load_env_file(HERE / ".env")
    try:
        library_db = resolve_library(args.library) / "library.db"
    except LibraryError as error:
        fail(str(error))
    if not library_db.is_file():
        fail(f"{library_db} not found; run build_library.py first")
    if not args.rekordbox_db.is_file():
        fail(f"rekordbox database not found: {args.rekordbox_db}")
    if rekordbox_is_running():
        fail("rekordbox is running; quit it before exporting")
    conn = sqlite3.connect(library_db)
    try:
        wanted = wanted_tags(conn, args.min_intensity)
        keep = validated_tags(conn)
        comments = wanted_comments(conn)
    finally:
        conn.close()
    backup = back_up(args.rekordbox_db)
    print(f"backup: {backup}")
    tracks, links, deleted = write_tags(args.rekordbox_db, wanted, keep, comments)
    print(f"{tracks} tracks tagged, {links} tags set, {deleted} unused tags deleted")


if __name__ == "__main__":
    main()
