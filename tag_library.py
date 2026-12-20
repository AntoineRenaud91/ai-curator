"""Analyse random tracks of the DJ library and append the results to analyses.jsonl.

Usage: uv run tag_library.py [--count N] [--repeat N] [--outdated N]
       [--bpm MIN MAX] [--jobs J]
       [--library DIR] [--rekordbox-db FILE]
"""

import argparse
import json
import logging
import os
import random
import sys
from collections.abc import Callable
from concurrent.futures import (
    Executor,
    Future,
    ProcessPoolExecutor,
    as_completed,
)
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import Any, NoReturn

from library import (
    DEFAULT_REKORDBOX_DB,
    HERE,
    MAX_LENGTH,
    LibraryError,
    Track,
    current_model,
    ends_with_partial_line,
    load_env_file,
    prompt_hash,
    read_analyses,
    read_rekordbox,
    resolve_library,
)
from tag_track import analyse_track, setup_logging
from vocabulary import load_vocabulary, proposed_terms

JSONL_NAME = "analyses.jsonl"
log = logging.getLogger("tag_library")


@dataclass(frozen=True)
class Selection:
    to_analyse: list[Track]
    skipped: list[tuple[str, str]]


@dataclass
class Summary:
    analysed: int = 0
    skipped: list[tuple[str, str]] = field(default_factory=lambda: [])
    failed: list[tuple[str, str]] = field(default_factory=lambda: [])


def select_tracks(
    tracks: list[Track],
    analyses: list[tuple[int, dict[str, Any]]],
    library: Path,
    count: int,
    repeat: int,
    outdated: int,
    model: str,
    prompt_hash: str,
    rng: random.Random,
) -> Selection:
    """Draw `count` tracks not yet analysed with this model and prompt,
    `repeat` tracks already analysed with them, and `outdated` tracks analysed
    only with another model or prompt."""
    analysed = {
        a.get("path")
        for _, a in analyses
        if a.get("model") == model and a.get("prompt_hash") == prompt_hash
    }
    known = {a.get("path") for _, a in analyses} - analysed
    fresh: list[Track] = []
    old: list[Track] = []
    done: list[Track] = []
    skipped: list[tuple[str, str]] = []
    for track in tracks:
        if not (library / track.path).is_file():
            skipped.append((track.path, "audio file not found"))
        elif track.length is not None and track.length > MAX_LENGTH:
            minutes = MAX_LENGTH // 60
            skipped.append(
                (track.path, f"longer than {minutes} min ({track.length:.0f} s)")
            )
        elif track.path in analysed:
            done.append(track)
        elif track.path in known:
            old.append(track)
        else:
            fresh.append(track)
    drawn = rng.sample(old, min(outdated, len(old)))
    chosen = {track.path for track in drawn}
    fresh += [track for track in old if track.path not in chosen]
    drawn += rng.sample(fresh, min(count, len(fresh)))
    drawn += rng.sample(done, min(repeat, len(done)))
    return Selection(drawn, skipped)


def run_batch(
    tracks: list[Track],
    library: Path,
    jsonl: Path,
    analyse: Callable[[Path], dict[str, Any]],
    executor: Executor,
    summary: Summary | None = None,
) -> Summary:
    """Analyse the tracks and append each success to jsonl, from this process only."""
    summary = summary or Summary()
    futures: dict[Future[dict[str, Any]], Track] = {
        executor.submit(analyse, library / track.path): track for track in tracks
    }
    for future in as_completed(futures):
        track = futures[future]
        try:
            record = future.result()
        except Exception as error:
            reason = f"{type(error).__name__}: {error}"
            log.error("%s | %s", track.path, reason)
            summary.failed.append((track.path, reason))
            continue
        line = json.dumps({"path": track.path, **record}, ensure_ascii=False)
        with jsonl.open("a", encoding="utf-8") as out:
            out.write(line + "\n")
            out.flush()
        summary.analysed += 1
    return summary


def format_summary(summary: Summary) -> str:
    lines = [f"analysed: {summary.analysed}"]
    for title, items in (("skipped", summary.skipped), ("failed", summary.failed)):
        lines.append(f"{title}: {len(items)}")
        lines.extend(f"  {path}: {reason}" for path, reason in items)
    return "\n".join(lines)


def setup_batch_logging() -> None:
    log_file = HERE / "logs" / "tag_library.log"
    log_file.parent.mkdir(exist_ok=True)
    log.setLevel(logging.INFO)
    handler = logging.FileHandler(log_file, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
    log.addHandler(handler)


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Analyse library tracks in batches.")
    parser.add_argument("--count", type=int, default=0, metavar="N")
    parser.add_argument("--repeat", type=int, default=0, metavar="N")
    parser.add_argument("--outdated", type=int, default=0, metavar="N")
    parser.add_argument(
        "--bpm",
        type=float,
        nargs=2,
        metavar=("MIN", "MAX"),
        help="keep only the tracks whose rekordbox BPM lies in this range",
    )
    parser.add_argument("--jobs", type=int, default=4, metavar="J")
    parser.add_argument("--library", type=Path, metavar="DIR")
    parser.add_argument("--rekordbox-db", type=Path, default=DEFAULT_REKORDBOX_DB)
    args = parser.parse_args(argv)
    if min(args.count, args.repeat, args.outdated) < 0 or args.jobs < 1:
        parser.error("--count, --repeat, --outdated: 0 or more; --jobs: 1 or more")
    if not args.count and not args.repeat and not args.outdated:
        parser.error("give --count, --repeat or --outdated")
    return args


def fail(message: str) -> NoReturn:
    print(f"error: {message}", file=sys.stderr)
    sys.exit(1)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    load_env_file(HERE / ".env")
    if not os.environ.get("OPENAI_API_KEY"):
        fail("OPENAI_API_KEY is not set (copy .env.example to .env and fill it in)")
    try:
        library = resolve_library(args.library)
        jsonl = library / JSONL_NAME
        incomplete = ends_with_partial_line(jsonl)
        if incomplete is not None:
            raise LibraryError(
                f"{jsonl} line {incomplete} is incomplete;"
                " remove it before running a batch"
            )
        tracks = read_rekordbox(args.rekordbox_db, library)
        analyses = read_analyses(jsonl)
        if args.bpm:
            low, high = args.bpm
            tracks = [
                track
                for track in tracks
                if track.bpm is not None and low <= track.bpm <= high
            ]
    except LibraryError as error:
        fail(str(error))
    selection = select_tracks(
        tracks,
        analyses,
        library,
        args.count,
        args.repeat,
        args.outdated,
        current_model(),
        prompt_hash(),
        random.Random(),
    )
    summary = Summary(skipped=selection.skipped)
    vocabulary = load_vocabulary(json.loads((HERE / "vocabulary.json").read_text()))
    proposed = proposed_terms(
        vocabulary,
        [
            a["astra"]
            for _, a in analyses
            if a.get("model") == current_model()
            and a.get("prompt_hash") == prompt_hash()
        ],
    )
    analyse = partial(analyse_track, proposed=proposed)
    setup_batch_logging()
    executor = ProcessPoolExecutor(max_workers=args.jobs, initializer=setup_logging)
    try:
        run_batch(selection.to_analyse, library, jsonl, analyse, executor, summary)
    except KeyboardInterrupt:
        executor.shutdown(wait=False, cancel_futures=True)
        print(format_summary(summary))
        sys.exit(130)
    executor.shutdown()
    print(format_summary(summary))


if __name__ == "__main__":
    main()
