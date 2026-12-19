# Library calibration Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use ose-flow:executing-plans (default) or ose-flow:subagent-driven-development to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Analyse library tracks in batches into an append-only `analyses.jsonl`, rebuild a queryable SQLite `library.db` from rekordbox, that file and `vocabulary.json`, with weighted (intensity 1–5) free tags.

**Architecture:** A shared module `library.py` holds everything both scripts need (env loading, rekordbox read, JSONL read, prompt hash). `tag_track.py` becomes a library function `analyse_track` plus a thin CLI that prints. `tag_library.py` draws tracks, runs `analyse_track` in a process pool and is the only writer of `analyses.jsonl`. `build_library.py` applies the vocabulary rules and writes `library.db` through a temporary file.

**Tech Stack:** Python 3.14, uv, essentia, openai, pyrekordbox, sqlite3 (stdlib), pytest, ruff, basedpyright strict.

**Spec:** `docs/ose-flow/specs/2026-12-19-library-calibration-design.md`

**Implementer model:** sonnet

## Global Constraints

- Always `uv` (`uv add`, `uv run`), never bare `pip`/`python`. Never PowerShell.
- New dependencies, and only these: `pyrekordbox` (project), `pytest` (dev group).
- `uv run ruff check .`, `uv run ruff format --check .` and `uv run basedpyright` (strict) pass after every task.
- Tests never call the OpenAI API nor open a rekordbox database.
- rekordbox is read, never written: never call `commit` on the `MasterDatabase`.
- Open rekordbox with `MasterDatabase(path=<db>)`; default db `~/Library/Pioneer/rekordbox/master.db`, option `--rekordbox-db`.
- Library folder: option `--library`, else env var `ASTRA_LIBRARY` (loaded from `.env` like `OPENAI_API_KEY`).
- `analyses.jsonl` is append-only, UTF-8, one JSON object per line, written only by the `tag_library.py` main process.
- `prompt_hash` = first 12 hex chars of SHA-256 of the bytes of `prompt.md` followed by the bytes of `schema.json`.
- Comments and docs describe the current state, never history.
- Commits: Conventional Commits with gitmoji (`feat: ✨ …`, `test: ✅ …`, `docs: 📝 …`, `chore: 🔧 …`), explicit `git add <files>`, ending with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Branch `feature/ai/library-calibration` (already checked out).

## Review Focus

1. **`analyses.jsonl` ends with a partial line after a crash** — the next batch must not glue its first line onto it; `tag_library.py` stops at start and names the line to remove (Task 4).
2. **Two rekordbox rows with the same `FolderPath`** — `tracks.path` is a primary key; keep the row with the smallest `ID`, warn about the other (Task 1).
3. **`analysed_at` values with different UTC offsets** — `latest` compares parsed datetimes, not strings (Task 6).
4. **Typo in a `vocabulary.json` top-level key** (`"genre"`) — silently having no rules would hide the error; the rebuild stops naming the key (Task 5).
5. **A worker raises something other than `TrackError`** (essentia `RuntimeError`, `KeyError`, pickling error) — counted as a failure, logged, batch continues (Task 4).

---

### Task 1: Shared module `library.py`, dependencies, configuration

**Files:**
- Create: `library.py`, `tests/test_library.py`, `vocabulary.json` (content `{}` + newline)
- Modify: `pyproject.toml`, `.env.example`, `tag_track.py` (import `load_env_file` and `HERE` from `library`, delete its own copies)

**Interfaces:**
- Produces (in `library.py`):
  - `HERE: Path` (repo folder), `DEFAULT_REKORDBOX_DB: Path`, `MAX_LENGTH = 1200`
  - `class LibraryError(Exception)` — fatal input problem; CLIs print `error: <msg>` and exit 1.
  - `@dataclass(frozen=True) class Track: path: str; rekordbox_id: str; artist: str | None; title: str | None; album: str | None; label: str | None; bpm: float | None; key: str | None; length: float | None; added_on: str | None`
  - `load_env_file(env_file: Path) -> None` (moved unchanged from `tag_track.py`)
  - `current_model() -> str` — `os.environ.get("ASTRA_MODEL") or "gpt-6.3-astra"`
  - `prompt_hash() -> str`
  - `resolve_library(option: Path | None) -> Path` — option, else `ASTRA_LIBRARY`; `LibraryError` naming the path if unset or not a directory.
  - `tracks_from_rows(rows: Iterable[Mapping[str, Any]], library: Path) -> list[Track]` — pure; rows have keys `ID, FolderPath, ArtistName, Title, AlbumName, LabelName, BPM, KeyName, Length, StockDate`.
  - `read_rekordbox(db: Path, library: Path) -> list[Track]` — the only pyrekordbox code in the repo.
  - `read_analyses(jsonl: Path) -> list[tuple[int, dict[str, Any]]]` — (1-based physical line number, object).
  - `ends_with_partial_line(jsonl: Path) -> int | None` — line number of a non-empty last line that is not valid JSON or lacks its final `\n`; `None` otherwise or if the file is missing.
  - `warn(message: str) -> None` — prints `warning: <message>` to stderr.

- [ ] **Step 1: Add dependencies and pytest config**

Run: `uv add pyrekordbox && uv add --dev pytest`
Add to `pyproject.toml`: `[tool.pytest.ini_options]` with `pythonpath = ["."]` and `testpaths = ["tests"]`.
Expected: `uv run python -c 'import pyrekordbox'` succeeds. If `uv add pyrekordbox` cannot resolve on Python 3.14 (its `sqlcipher3` wheels), stop and report: the project floor is fixed by essentia.

- [ ] **Step 2: Write the failing tests in `tests/test_library.py`**

```python
def test_read_analyses_ignores_truncated_last_line(tmp_path):
    f = tmp_path / "analyses.jsonl"
    f.write_text('{"path": "a"}\n{"path": "b"}\n{"path": "c", "astr', encoding="utf-8")
    assert read_analyses(f) == [(1, {"path": "a"}), (2, {"path": "b"})]

def test_read_analyses_rejects_invalid_middle_line(tmp_path):
    f = tmp_path / "analyses.jsonl"
    f.write_text('{"path": "a"}\nnot json\n{"path": "c"}\n', encoding="utf-8")
    with pytest.raises(LibraryError, match="line 2"):
        read_analyses(f)

def test_read_analyses_missing_file_is_empty(tmp_path):
    assert read_analyses(tmp_path / "none.jsonl") == []

def test_ends_with_partial_line(tmp_path):
    f = tmp_path / "analyses.jsonl"
    f.write_text('{"path": "a"}\n', encoding="utf-8")
    assert ends_with_partial_line(f) is None
    f.write_text('{"path": "a"}\n{"path": "b"}', encoding="utf-8")   # valid JSON, no newline
    assert ends_with_partial_line(f) == 2
    f.write_text('{"path": "a"}\n{"pa', encoding="utf-8")
    assert ends_with_partial_line(f) == 2

def test_prompt_hash_is_12_hex():
    h = prompt_hash()
    assert len(h) == 12 and int(h, 16) >= 0

def test_tracks_from_rows(tmp_path, capsys):
    lib = tmp_path / "lib"
    row = dict(ID="7", FolderPath=str(lib / "aiff/A - B.aiff"), ArtistName="A", Title="B",
               AlbumName=None, LabelName="L", BPM=12050, KeyName="Am", Length=226,
               StockDate="2024-01-02")
    outside = dict(row, ID="8", FolderPath="/elsewhere/x.mp3")
    dup = dict(row, ID="9")
    tracks = tracks_from_rows([dup, row, outside], lib)
    assert tracks == [Track("aiff/A - B.aiff", "7", "A", "B", None, "L", 120.5, "Am", 226.0, "2024-01-02")]
    err = capsys.readouterr().err
    assert "/elsewhere/x.mp3" in err and "aiff/A - B.aiff" in err
```
Duplicates: keep smallest `ID` compared as int, warn naming the path. Output sorted by `path`.

- [ ] **Step 3: Run tests to verify they fail**

Run: `uv run pytest tests/test_library.py -v`
Expected: FAIL, `ModuleNotFoundError: No module named 'library'`.

- [ ] **Step 4: Implement `library.py`**

- `read_analyses`: skip blank lines; a JSON error on the last non-blank line is ignored, elsewhere raises `LibraryError(f"{jsonl}: line {n} is not valid JSON")`.
- `read_rekordbox`: `LibraryError` naming the path if `db` is not a file. `MasterDatabase(path=db)`, iterate `get_content()`, skip rows with truthy `rb_local_deleted`, build the mappings, `close()` in `finally`, delegate to `tracks_from_rows`. pyrekordbox is untyped: confine `Any`/`cast` and any `# pyright: ignore[...]` to this function.
- `tracks_from_rows`: relative path via `Path(FolderPath).relative_to(library)` as POSIX string; on `ValueError` warn `track outside the library, ignored: <FolderPath>`. `bpm = BPM / 100`, `length = float(Length)`.
- Append `ASTRA_LIBRARY=` to `.env.example` with a comment line `# Folder of the DJ library (analyses.jsonl and library.db live there)`.

- [ ] **Step 5: Run tests to verify they pass**

Run: `uv run pytest tests/test_library.py -v && uv run ruff check . && uv run ruff format --check . && uv run basedpyright`
Expected: all PASS, 0 errors.

- [ ] **Step 6: Smoke-read the real rekordbox database (read-only)**

Run: `uv run python -c 'from pathlib import Path; import library as l; t = l.read_rekordbox(l.DEFAULT_REKORDBOX_DB, Path("/Volumes/TonioDrive/Plutonio'"'"'s Tracks")); print(len(t), t[0])'`
Expected: about 1 200 tracks, first one with a relative path such as `aiff/…`. If the drive is not mounted, note it and continue.

- [ ] **Step 7: Commit**

```bash
git add library.py tests/test_library.py vocabulary.json pyproject.toml uv.lock .env.example tag_track.py
git commit -m "feat: ✨ add the shared library module (rekordbox, analyses, prompt hash)"
```

---

### Task 2: `tag_track.py` — new measures and exception-based interface

**Files:**
- Modify: `tag_track.py`
- Test: `tests/test_tag_track.py`

**Interfaces:**
- Consumes: `library.HERE`, `library.load_env_file`.
- Produces:
  - `class TrackError(Exception)` — every failure inside the analysis path (unreadable file, unsupported extension, missing ffmpeg/ffprobe, essentia, conversion, size, OpenAI error, refusal, invalid JSON). `fail()` remains only for CLI argument errors and is no longer called from the analysis path.
  - `window_loudness_lufs(short_term: NDArray[np.float64], start: float, length: float) -> float` — short-term LUFS sampled every 0.1 s; power average of indices `[round(start*10), round((start+length)*10))`, back to dB, rounded to 0.1.
  - `window_low_db(low: NDArray[np.float32], start: float, length: float, rate: int = 44100) -> float` — `10·log10(mean(low²) + 1e-12)` over samples `[round(start*rate), round((start+length)*rate))`, rounded to 0.1.
  - `measure_track(track: Path) -> tuple[dict[str, Any], list[tuple[str, float]], float]` — measures keys in this order: `bpm, key, camelot, loudness_lufs, loudness_peak_lufs, loudness_break_lufs, low_peak_db, duration`. `loudness_break_lufs` uses the snapped `quietest section` start, `None` without that excerpt; `low_peak_db` uses the snapped `loudest section` start; `duration = round(len(mono) / 44100, 1)`.

- [ ] **Step 1: Write the failing tests**

```python
def test_window_loudness_is_power_average():
    st = np.array([-10.0] * 10 + [-20.0] * 10)            # 2 s at 0.1 s
    assert window_loudness_lufs(st, 0.0, 1.0) == -10.0
    assert window_loudness_lufs(st, 0.0, 2.0) == round(10 * np.log10((0.1 + 0.01) / 2), 1)  # -12.6

def test_window_low_db():
    low = np.concatenate([np.zeros(44100), np.full(44100, 0.1)]).astype(np.float32)
    assert window_low_db(low, 1.0, 1.0) == -20.0

def test_unsupported_extension_raises(tmp_path):
    f = tmp_path / "x.txt"; f.write_text("x")
    with pytest.raises(TrackError):
        check_input(f)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_tag_track.py -v`
Expected: FAIL with `ImportError` on `window_loudness_lufs` / `TrackError`.

- [ ] **Step 3: Implement**

Add the two helpers and `TrackError`; in `measure_track` compute the new measures after `pick_excerpts` from the snapped starts; replace `fail(...)` with `raise TrackError(...)` in `check_input` (file/extension checks only; the `OPENAI_API_KEY` check moves to `main`), `duration`, `measure_track`, `prepare_audio`, `to_data_url`, `analyse`. `main` catches `TrackError` and calls `fail(str(error))`.

- [ ] **Step 4: Run tests and checks**

Run: `uv run pytest -v && uv run ruff check . && uv run ruff format --check . && uv run basedpyright`
Expected: PASS, 0 errors.

- [ ] **Step 5: Commit**

```bash
git add tag_track.py tests/test_tag_track.py
git commit -m "feat: ✨ measure break loudness, bass power and duration; raise TrackError"
```

---

### Task 3: Weighted tags — schema, prompt, analysis record

**Files:**
- Modify: `schema.json`, `prompt.md`, `tag_track.py`

**Interfaces:**
- Consumes: `TrackError`, `measure_track` (Task 2); `library.current_model`, `library.prompt_hash`.
- Produces:
  - `ask_astra(content: list[ResponseUserInputContentParam]) -> tuple[dict[str, Any], dict[str, int]]` (renamed from `analyse`) — returns Astra's JSON unchanged (no lower-casing, no filtering) and `{"input_tokens": …, "output_tokens": …}` from `response.usage`. Empty `output_text` (refusal or `incomplete`) raises `TrackError` with `response.status` and `response.incomplete_details`.
  - `analyse_track(track: Path, full: bool = False, clip: float | None = None, start: float | None = None) -> dict[str, Any]` — returns the record without `path`, keys in order: `analysed_at` (`datetime.now().astimezone().isoformat(timespec="seconds")`), `model`, `prompt_hash`, `usage`, `measures`, `excerpts` (`[{"role", "start", "end"}]`, seconds rounded to 0.1; `[]` with `full` or `clip`), `astra`. Does not set up logging. Raises `TrackError`.

- [ ] **Step 1: Rewrite `schema.json`**

Keep `bpm_factor` as is. `energy`: integer 1–5, description `"Energy from the kick and bass, independent of BPM: 1 no beat, 5 hits hard"`. `genres`, `atmosphere`, `movement`, `elements`: `{"type": "array", "items": TAG}` with
`TAG = {"type": "object", "properties": {"tag": {"type": "string", "description": "English, lower-case"}, "intensity": {"type": "integer", "minimum": 1, "maximum": 5}}, "required": ["tag", "intensity"], "additionalProperties": false}`.
`description`: `"Two to three sentences describing the track"`. All seven fields required, `additionalProperties: false`.

- [ ] **Step 2: Rewrite `prompt.md`**

Keep the first line, `## What you hear` and `## Measured tempo` verbatim. Replace the rest with:

```markdown
Listen to what you hear of the track and tag it freely in each category below, in English and lower-case. Give each tag an intensity from 1 to 5. Give at most 6 tags per category; a category may stay empty.

## Intensity

- 1: a trace, barely noticeable.
- 2: present but secondary.
- 3: clearly present.
- 4: a trait that defines the track.
- 5: dominant, the first thing you would mention.

For a genre, the intensity says how much the track belongs to that genre.

## Categories

- `genres`: the genre or genres the track belongs to.
- `atmosphere`: the character of the sounds and the mood they set: timbre, colour, emotion, acoustic or cultural origin of the sounds.
- `movement`: only the groove of the drums and bass, how the rhythm is built: straight or swung, on the beat or off-beat, linear or broken, shaped or not by echo and reverb. Energy is not part of it.
- `elements`: the instruments, voices and sounds in the foreground; the intensity says how far forward they are. A sound present in almost every track (kick, hi-hats) is listed only when it stands out.
- `energy`: an integer from 1 to 5 (see the scale below).
- `description`: 2 to 3 sentences describing the track.

## Energy scale

Energy does not depend on BPM and is judged mostly on the bass.

- 1: no beat, very light, ambient.
- 2: light beat, discreet bass.
- 3: settled groove, bass present without weighing.
- 4: powerful kick and bass, it makes you dance.
- 5: it hits hard, intense bass, makes you stomp.
```
Order of sections: intro, Intensity, Categories, What you hear, Measured tempo, Energy scale.

- [ ] **Step 3: Implement `ask_astra` and `analyse_track`; slim `main`**

Move the body of `main` after argument parsing into `analyse_track`. In default mode, take the track length for the opening message from `measures["duration"]` instead of ffprobe. `main`: parse args, `load_env_file`, check `OPENAI_API_KEY` (`fail` if unset), `setup_logging`, call `analyse_track`, print `json.dumps(record, indent=2, ensure_ascii=False)`; no file written; delete the `out/` writing code.

- [ ] **Step 4: Checks**

Run: `uv run pytest -v && uv run ruff check . && uv run ruff format --check . && uv run basedpyright && uv run python -c 'import json; json.load(open("schema.json"))'`
Expected: PASS, 0 errors.

- [ ] **Step 5: Real run on one track (one API call)**

Run: `uv run tag_track.py "/Volumes/TonioDrive/Plutonio's Tracks/aiff/Stavroz - Para Rio.aiff"` (any track if absent)
Expected: JSON on stdout with the seven record keys, `measures.loudness_break_lufs`/`low_peak_db`/`duration` filled, tags as `{"tag", "intensity"}` objects; no new file in `out/`. Also `uv run tag_track.py /nonexistent.aiff; echo $?` prints `error: …` and `1`.

- [ ] **Step 6: Commit**

```bash
git add schema.json prompt.md tag_track.py
git commit -m "feat: ✨ ask for weighted tags and return the analysis record"
```

---

### Task 4: Batch `tag_library.py`

**Files:**
- Create: `tag_library.py`, `tests/test_tag_library.py`

**Interfaces:**
- Consumes: `library.*` (Task 1), `tag_track.analyse_track`, `tag_track.setup_logging`, `tag_track.TrackError` (Task 3).
- Produces:
  - `@dataclass(frozen=True) class Selection: to_analyse: list[Track]; skipped: list[tuple[str, str]]` (path, reason)
  - `select_tracks(tracks: list[Track], analyses: list[tuple[int, dict[str, Any]]], library: Path, count: int, repeat: int, model: str, prompt_hash: str, rng: random.Random) -> Selection`
  - `@dataclass class Summary: analysed: int; skipped: list[tuple[str, str]]; failed: list[tuple[str, str]]`
  - `run_batch(tracks: list[Track], library: Path, jsonl: Path, analyse: Callable[[Path], dict[str, Any]], executor: Executor) -> Summary`
  - CLI `tag_library.py [--count N] [--repeat N] [--jobs J=4] [--library DIR] [--rekordbox-db FILE]`

- [ ] **Step 1: Write the failing tests**

```python
# helper: make_track(path, length=200.0) -> Track; create audio files under tmp_path/"lib"
def test_select_count_draws_unanalysed_eligible_tracks(tmp_path): 
    # tracks a,b,c,d exist; d.length = 1300; e has no file; a analysed with current model+hash,
    # b analysed with another prompt_hash
    sel = select_tracks(tracks, analyses, lib, count=10, repeat=0, model="m", prompt_hash="h", rng=random.Random(0))
    assert sorted(t.path for t in sel.to_analyse) == ["b", "c"]
    assert dict(sel.skipped) == {"d": "longer than 20 min (1300 s)", "e": "audio file not found"}

def test_select_repeat_draws_analysed_tracks(tmp_path):
    sel = select_tracks(..., count=0, repeat=5, ...)
    assert [t.path for t in sel.to_analyse] == ["a"]

def test_select_count_is_capped(tmp_path):
    assert len(select_tracks(..., count=1, repeat=0, ...).to_analyse) == 1

def test_run_batch_appends_successes_and_counts_failures(tmp_path):
    def fake(p: Path) -> dict[str, Any]:
        if p.name == "bad": raise ValueError("boom")
        return {"analysed_at": "2026-12-19T10:00:00+01:00"}
    with ThreadPoolExecutor(2) as ex:
        s = run_batch([make_track("ok"), make_track("bad")], lib, jsonl, fake, ex)
    assert s.analysed == 1 and [p for p, _ in s.failed] == ["bad"]
    assert read_analyses(jsonl) == [(1, {"path": "ok", "analysed_at": "2026-12-19T10:00:00+01:00"})]

def test_main_stops_on_partial_last_line(tmp_path, monkeypatch, capsys):
    # lib/analyses.jsonl = '{"path": "a"}\n{"pa'; monkeypatch.setenv("OPENAI_API_KEY", "x");
    # db need not exist: the partial-line check runs before read_rekordbox
    with pytest.raises(SystemExit) as e: main(["--count", "1", "--library", str(lib), "--rekordbox-db", str(db)])
    assert e.value.code == 1 and "line 2" in capsys.readouterr().err
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_tag_library.py -v`
Expected: FAIL, `ModuleNotFoundError: No module named 'tag_library'`.

- [ ] **Step 3: Implement `tag_library.py`**

- "Analysed" = a line with `model` and `prompt_hash` equal to the current ones. Ineligible tracks (file `library / path` missing → `"audio file not found"`; `length > MAX_LENGTH` → `f"longer than 20 min ({length:.0f} s)"`) are removed from the pool before drawing and reported in `skipped`. `--count` draws `min(N, pool)` from eligible unanalysed tracks, `--repeat` from eligible analysed ones, with `rng.sample`.
- `run_batch`: submits `analyse(library / track.path)` per track; on each completed future, appends `json.dumps({"path": track.path, **record}, ensure_ascii=False) + "\n"` to `jsonl` (mode `"a"`, UTF-8) and flushes. Any exception → `failed` with `f"{type(e).__name__}: {e}"`, and the same line logged with the track path to `logs/tag_library.log` (logger with a `FileHandler` under `HERE / "logs"`).
- `main(argv: list[str] | None = None) -> None`: `argparse`; error if neither `--count` nor `--repeat`; `load_env_file(HERE / ".env")`; `OPENAI_API_KEY` check; `resolve_library`; then, before `read_rekordbox`, `ends_with_partial_line(library / "analyses.jsonl")` → `error: <file> line N is incomplete; remove it before running a batch`, exit 1; any `LibraryError` → `error: …`, exit 1. Run with `ProcessPoolExecutor(max_workers=jobs, initializer=setup_logging)`. On `KeyboardInterrupt`: `shutdown(wait=False, cancel_futures=True)`, print the summary, exit 130.
- Summary on stdout: `analysed: N`, then `skipped: N` with one `  <path>: <reason>` line each, then `failed: N` likewise.

- [ ] **Step 4: Run tests and checks**

Run: `uv run pytest -v && uv run ruff check . && uv run ruff format --check . && uv run basedpyright`
Expected: PASS, 0 errors.

- [ ] **Step 5: Commit**

```bash
git add tag_library.py tests/test_tag_library.py
git commit -m "feat: ✨ analyse random library tracks in batches into analyses.jsonl"
```

---

### Task 5: Vocabulary rules

**Files:**
- Create: `vocabulary.py`, `tests/test_vocabulary.py`

**Interfaces:**
- Produces (in `vocabulary.py`):
  - `CATEGORIES = ("genres", "atmosphere", "movement", "elements")`
  - `class VocabularyError(Exception)`
  - `@dataclass(frozen=True) class Term: name: str; definition: str | None`
  - `@dataclass class CategoryRules: terms: list[Term]; lookup: dict[str, str]; dropped: set[str]` (`lookup`: normalised name or alias → term name)
  - `normalise(word: str) -> str` — lower-case, strip, collapse runs of whitespace to one space.
  - `load_vocabulary(data: dict[str, Any]) -> dict[str, CategoryRules]` — names, aliases and dropped words are normalised before use.
  - `resolve_tags(tags: list[dict[str, Any]], rules: CategoryRules | None) -> dict[str, tuple[int, str]]` — term name → (intensity, raw), in first-appearance order.

- [ ] **Step 1: Write the failing tests**

```python
VOC = {"elements": {"terms": [{"name": "vocal samples", "definition": "Short voice fragments",
       "aliases": ["vocal sample", "vocal chops"]}], "dropped": ["hi-hats"]}}

def test_normalise():                      # rule 1
    assert normalise("  Vocal   Chops ") == "vocal chops"

def test_alias_maps_to_term():             # rule 2
    r = load_vocabulary(VOC)["elements"]
    assert resolve_tags([{"tag": "Vocal Chops", "intensity": 3}], r) == {"vocal samples": (3, "vocal chops")}

def test_dropped_word_is_removed():        # rule 3
    assert resolve_tags([{"tag": "hi-hats", "intensity": 4}], load_vocabulary(VOC)["elements"]) == {}

def test_unknown_word_becomes_candidate(): # rule 4
    assert resolve_tags([{"tag": "Flute", "intensity": 2}], None) == {"flute": (2, "flute")}

def test_same_term_keeps_highest():        # rule 5
    tags = [{"tag": "vocal sample", "intensity": 2}, {"tag": "vocal chops", "intensity": 4}]
    assert resolve_tags(tags, load_vocabulary(VOC)["elements"]) == {"vocal samples": (4, "vocal chops")}

def test_word_under_two_terms_stops():     # rule 6
    bad = {"movement": {"terms": [{"name": "rolling", "definition": None, "aliases": ["driving"]},
                                  {"name": "driving", "definition": None, "aliases": []}]}}
    with pytest.raises(VocabularyError, match=r"driving.*movement|movement.*driving"):
        load_vocabulary(bad)

def test_word_in_term_and_dropped_stops(): # rule 6
    bad = {"elements": {"terms": [{"name": "hi-hats", "definition": None, "aliases": []}], "dropped": ["Hi-Hats"]}}
    with pytest.raises(VocabularyError, match="hi-hats"):
        load_vocabulary(bad)

def test_unknown_category_stops():
    with pytest.raises(VocabularyError, match="genre"):
        load_vocabulary({"genre": {"terms": []}})
```
`terms`, `aliases`, `dropped` and `definition` are each optional in the JSON (default empty / `None`).

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_vocabulary.py -v`
Expected: FAIL, `ModuleNotFoundError: No module named 'vocabulary'`.

- [ ] **Step 3: Implement `vocabulary.py`**

Error message format: `f"{word!r} appears twice in category {category!r}"` and `f"unknown category {key!r} in vocabulary.json"`. Rule 5 tie: the first tag wins.

- [ ] **Step 4: Run tests and checks**

Run: `uv run pytest -v && uv run ruff check . && uv run ruff format --check . && uv run basedpyright`
Expected: PASS, 0 errors.

- [ ] **Step 5: Commit**

```bash
git add vocabulary.py tests/test_vocabulary.py
git commit -m "feat: ✨ map raw tags to vocabulary terms"
```

---

### Task 6: Database rebuild `build_library.py`

**Files:**
- Create: `build_library.py`, `tests/test_build_library.py`

**Interfaces:**
- Consumes: `library.Track`, `library.read_rekordbox`, `library.read_analyses`, `library.resolve_library`, `library.warn`, `library.LibraryError` (Task 1); `vocabulary.*` (Task 5).
- Produces:
  - `SCHEMA: str` — the spec's DDL verbatim (`tracks`, `analyses`, `tags`, `analysis_tags`, view `track_tags`).
  - `build_database(target: Path, tracks: list[Track], analyses: list[tuple[int, dict[str, Any]]], vocabulary: dict[str, CategoryRules]) -> None`
  - `main(argv: list[str] | None = None) -> None` — CLI `build_library.py [--library DIR] [--rekordbox-db FILE]`.

- [ ] **Step 1: Write the failing tests**

Fixture helper `line(path, analysed_at, prompt_hash="h", **astra)` returns a full record (measures with `bpm: 100.0`, `astra` with `bpm_factor: 1`, `energy: 3`, empty tag lists overridden by `astra`, usage 10/5).

```python
def test_latest_is_most_recent_then_highest_line(tmp_path):
    rows = [(1, line("a", "2026-12-19T10:00:00+01:00", "h1")),
            (2, line("a", "2026-12-19T11:00:00+01:00", "h2")),
            (3, line("a", "2026-12-19T11:00:00+01:00", "h1")),
            (4, line("b", "2026-12-19T10:00:00+00:00")),
            (5, line("b", "2026-12-19T10:30:00+01:00"))]   # 09:30 UTC, older than line 4
    build_database(db, [track("a"), track("b")], rows, {})
    assert query(db, "SELECT id FROM analyses WHERE latest = 1 ORDER BY id") == [(3,), (4,)]

def test_unknown_path_is_skipped_with_warning(tmp_path, capsys):
    build_database(db, [track("a")], [(1, line("zzz", "2026-12-19T10:00:00+01:00"))], {})
    assert query(db, "SELECT count(*) FROM analyses") == [(0,)]
    assert "zzz" in capsys.readouterr().err

def test_bpm_factor_and_tags(tmp_path):
    rec = line("a", "2026-12-19T10:00:00+01:00", bpm_factor=0.5,
               elements=[{"tag": "Vocal Chops", "intensity": 3}, {"tag": "hi-hats", "intensity": 5}])
    build_database(db, [track("a")], [(1, rec)], load_vocabulary(VOC))
    assert query(db, "SELECT bpm, bpm_measured FROM analyses") == [(50.0, 100.0)]
    assert query(db, "SELECT category, tag, intensity FROM track_tags") == [("elements", "vocal samples", 3)]
    assert query(db, "SELECT name, status FROM tags ORDER BY id") == [("vocal samples", "validated")]

def test_validated_terms_inserted_without_tracks(tmp_path):
    build_database(db, [], [], load_vocabulary(VOC))
    assert query(db, "SELECT category, name, definition, status FROM tags") == [
        ("elements", "vocal samples", "Short voice fragments", "validated")]

def test_rebuild_is_deterministic(tmp_path):
    build_database(tmp_path / "1.db", tracks, rows, voc)
    build_database(tmp_path / "2.db", tracks, rows, voc)
    assert dump(tmp_path / "1.db") == dump(tmp_path / "2.db")      # "\n".join(conn.iterdump())

def test_existing_db_is_replaced(tmp_path):
    db.write_text("garbage"); build_database(db, [track("a")], [], {})
    assert query(db, "SELECT path FROM tracks") == [("a",)]
    assert not (tmp_path / "library.db.tmp").exists()
```
Use VOC from Task 5's tests (copy it into this test file). Rows for the determinism test include candidate tags across two analyses.

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_build_library.py -v`
Expected: FAIL, `ModuleNotFoundError: No module named 'build_library'`.

- [ ] **Step 3: Implement `build_library.py`**

- Write to `target.with_name(target.name + ".tmp")` (delete it first if present), `PRAGMA foreign_keys = ON`, `executescript(SCHEMA)`, one transaction, close, then `os.replace(tmp, target)`.
- `tracks`: one row per `Track` (`rekordbox_bpm = bpm`, `rekordbox_key = key`, `duration = length`, `added_on`).
- `tags` ids, deterministic: validated terms first, in `CATEGORIES` order then file order; candidates get ids in order of first appearance, walking analyses by line number and categories in `CATEGORIES` order.
- `analyses`: `id` = line number; `bpm = round(measures.bpm * astra.bpm_factor, 1)`; `bpm_measured = measures.bpm`; `latest` = 1 for the max of `(datetime.fromisoformat(analysed_at), id)` per path among kept rows.
- `main`: `load_env_file`, `resolve_library`, `read_rekordbox`, `read_analyses(library / "analyses.jsonl")`, `load_vocabulary(json.load(HERE / "vocabulary.json"))`, `build_database(library / "library.db", …)`; print `N tracks, M analyses, K tags (V validated, C candidate)`. `LibraryError` / `VocabularyError` → `error: …`, exit 1.

- [ ] **Step 4: Run tests and checks**

Run: `uv run pytest -v && uv run ruff check . && uv run ruff format --check . && uv run basedpyright`
Expected: PASS, 0 errors.

- [ ] **Step 5: Commit**

```bash
git add build_library.py tests/test_build_library.py
git commit -m "feat: ✨ rebuild library.db from rekordbox, analyses and vocabulary"
```

---

### Task 7: Documentation and 3-track trial

**Files:**
- Modify: `README.md`, `docs/ose-flow/specs/2026-12-13-astra-tagger-design.md`

**Interfaces:**
- Consumes: the CLIs of Tasks 3, 4 and 6.

- [ ] **Step 1: Update `README.md`**

Describe: install (`ASTRA_LIBRARY` in `.env`); `tag_track.py` prints the record (keys and measures, including `loudness_break_lufs`, `low_peak_db`, `duration`), writes nothing; weighted tags and the 1–5 intensity scale; `tag_library.py` options, "analysed" definition, skips and summary, `analyses.jsonl` format and append-only rule; `build_library.py`, the tables and the `track_tags` view with one example query (organic intensity ≥ 4, ethnic ≤ 2, `bpm BETWEEN 100 AND 110` on `latest = 1`); `vocabulary.json` format and the six rules; `uv run pytest`. Remove the `out/` paragraph.

- [ ] **Step 2: Update the 2026-12-13 spec**

Rewrite the sections that the new design changes, as the current state: Périmètre (batch exists in `tag_library.py`; tags weighted; no tag examples in the prompt), Prompt, Sortie (record format, stdout only), Mesures locales (three new measures), Structure table (new files, `out/` removed, `vocabulary.json`, `tests/`, `library.py`, `vocabulary.py`), and point to the 2026-12-19 spec for the batch, the database and the vocabulary.

- [ ] **Step 3: Real trial on 3 tracks (3 API calls)**

Run: `uv run tag_library.py --count 3 && uv run build_library.py && sqlite3 "/Volumes/TonioDrive/Plutonio's Tracks/library.db" "SELECT path, category, tag, intensity FROM track_tags ORDER BY path, category, intensity DESC"`
Expected: summary `analysed: 3`; `analyses.jsonl` has 3 lines with `path`, `prompt_hash`, `usage`; `library.db` lists their tags as `candidate`. Run `uv run build_library.py` a second time: same counts. Do not launch `--count 97`: that and the following steps of the spec's "Déroulé" are run in session with the human.

- [ ] **Step 4: Full checks**

Run: `uv run pytest -v && uv run ruff check . && uv run ruff format --check . && uv run basedpyright`
Expected: PASS, 0 errors.

- [ ] **Step 5: Commit**

```bash
git add README.md docs/ose-flow/specs/2026-12-13-astra-tagger-design.md
git commit -m "docs: 📝 describe weighted tags, batch, database and vocabulary"
```
