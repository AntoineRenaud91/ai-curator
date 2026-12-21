# ai-curator

An AI assistant for curating a DJ library and selecting tracks for a set. It
listens to the tracks of a rekordbox collection with the OpenAI GPT-6.3 Astra
audio model, describes each one with weighted tags, and writes the result back
to rekordbox.

1. **Analyse**: `tag_library.py` sends excerpts of each track to Astra and
   appends its answer to `analyses.jsonl`: weighted tags (genres, atmosphere,
   movement, elements), energy 1–10 and a description, next to local measures
   (BPM, key, loudness).
2. **Build**: `build_library.py` maps the tags to the terms of
   `vocabulary.json` and rebuilds `library.db`, a SQLite database to query
   ("organic but barely ethnic, 100–110 BPM, energy 2").
3. **Export**: `export_rekordbox.py` writes the defining tags and the energy
   level of each track as rekordbox My Tags, and its description as its
   comment.

rekordbox is read by the first two steps and written only by the third.

## Install

```bash
brew install ffmpeg   # needed for .flac, .aif, .aiff and oversized tracks
uv sync               # Python 3.14: essentia only ships wheels for it
cp .env.example .env  # then set OPENAI_API_KEY and ASTRA_LIBRARY
```

`ASTRA_LIBRARY` is the folder of the DJ library: `analyses.jsonl` and
`library.db` live there, and the paths of the tracks are relative to it.
`--library` overrides it. The scripts load `.env` from their own folder; a
variable already set in the shell takes precedence.

## Analyse one track

```bash
uv run tag_track.py <audio_file> [--full | --clip N [--start S]]
```

The analysis record is printed on stdout; nothing is written to disk.

- By default the script sends a few excerpts of 16 bars each, picked
  deterministically from the whole track by short-term loudness and energy
  below 150 Hz: the loudest section, the quietest section between 20 % and
  80 % of the track (usually the breakdown) and, from 5 minutes, a typical
  section. Excerpts stay clear of the intro and outro, never overlap and start
  on a beat. Each one is sent with its role and position.
- `--full` sends the whole track instead.
- `--clip N` sends only N seconds of the track, converted to mp3. The excerpt
  is taken from the middle of the track (a DJ intro is often drums only);
  `--start S` starts it at S seconds instead. A short clip keeps the cost low.
- Accepted formats: `.wav`, `.mp3`, `.m4a`, `.ogg`, `.webm` are sent as is
  when they fit the 50 MiB limit below; `.flac`, `.aif`, `.aiff`, and any
  file over that limit (a full-length WAV, for instance), are converted to mp3
  192 kbps in a temporary directory first. The original file is never modified.
- The duration of each step (measure, prepare audio, encode, astra, total) is
  printed on stderr and appended to `logs/tag_track.log`.
- `ASTRA_MODEL` selects the model (default `gpt-6.3-astra`; `gpt-6-astra`
  also exists).
- The file sent must fit in 50 MiB once base64-encoded; the API also caps a
  track at 20 minutes. Cost: about 1,200 input tokens per minute of audio.

The prompt sent to the model is `prompt.md` followed by the names and
definitions of the terms of `vocabulary.json`, then, in a batch, by the
words Astra proposed in the analyses already made with this model and prompt
that `vocabulary.json` neither names nor drops; the output format is
`schema.json`. A change of `vocabulary.json` leaves `prompt_hash` as it is, so
the terms can grow without making the analyses outdated.

### Record

| Key | Content |
|---|---|
| `analysed_at` | Local time with UTC offset. |
| `model` | Model used. |
| `prompt_hash` | First 12 hex characters of the SHA-256 of `prompt.md` followed by `schema.json`. |
| `usage` | `input_tokens` and `output_tokens` reported by the API. |
| `measures` | Local, deterministic measures (below). |
| `excerpts` | `role`, `start`, `end` in seconds of the excerpts sent; empty with `--full` and `--clip`. |
| `astra` | Astra's answer, unchanged: `bpm_factor`, `genres`, `atmosphere`, `movement`, `elements`, `energy_10`, `description`. |

Measures, made by essentia on the whole track (the same file always gives the
same values):

- `bpm` and `key`, `camelot` (Camelot wheel, e.g. `4A`);
- `loudness_lufs`: integrated loudness;
- `loudness_peak_lufs`: loudness of the loudest 8 bars;
- `loudness_break_lufs`: loudness of the quietest-section excerpt, `null`
  without that excerpt;
- `low_peak_db`: power below 150 Hz over the loudest-section excerpt, in dB;
- `duration`: seconds.

The measured BPM is sent to the model with the audio to help it place the
genre; the model may only halve or double it (`bpm_factor`).

### Weighted tags

`movement` rates every known term from 0 (absent) to 5; a 0 is left out of
`library.db`. `genres`, `atmosphere`, `movement` and `elements` are lists of
`{"tag": "...", "intensity": 1-5}`, at most 6 per category, in English and
lower-case. Intensity scale:

| Intensity | Meaning |
|---|---|
| 1 | A trace, barely noticeable |
| 2 | Present but secondary |
| 3 | Clearly present |
| 4 | A trait that defines the track |
| 5 | Dominant, the first thing you would mention |

For a genre, the intensity says how much the track belongs to that genre.
`energy_10` is an integer from 1 (no beat, ambient) to 10 (as hard as it gets), judged
mostly on the bass.

## Analyse the library in batches

```bash
uv run tag_library.py [--count N] [--repeat N] [--outdated N] [--bpm MIN MAX] [--jobs J] [--library DIR] [--rekordbox-db FILE]
```

The tracks come from the rekordbox database (read-only; default
`~/Library/Pioneer/rekordbox/master.db`, `--rekordbox-db` to change it).

- A track is "analysed" when `analyses.jsonl` has a line with the current
  `model` and `prompt_hash`.
- `--count N` draws N random tracks among those not analysed; `--repeat N`
  draws N among those already analysed and analyses them once more;
  `--outdated N` draws N among those analysed only with another model or
  prompt. At least one of the three is required; they add up.
- `--bpm MIN MAX` keeps only the tracks whose rekordbox BPM lies in the range.
- `--jobs J` runs J analyses in parallel (default 4).
- A track whose audio file is missing, or longer than 20 minutes, is skipped.
  A failed analysis (OpenAI error, refusal, unreadable file) is logged to
  `logs/tag_library.log` and the batch goes on.
- The summary lists the number of analysed tracks, then the skipped and failed
  ones with the reason.
- `Ctrl+C` keeps the lines already written and prints the summary.

`analyses.jsonl` is append-only: one JSON object per line, UTF-8, the record
above preceded by `path` (relative to the library folder). Only the batch
process writes it, one line at the end of each successful analysis. If a crash
leaves a partial last line, the next batch stops and names the line to remove;
readers ignore an invalid last line.

## Rebuild the database

```bash
uv run build_library.py [--library DIR] [--rekordbox-db FILE]
```

`library.db` is rebuilt entirely from rekordbox, `analyses.jsonl` and
`vocabulary.json`, in a temporary file that then replaces it; the same inputs
give the same content. Tables:

- `tracks`: every rekordbox track of the library folder, analysed or not;
- `analyses`: every line of `analyses.jsonl` (`id` is the line number), with
  the measures, `bpm` (measured BPM times `bpm_factor`), `bpm_measured`,
  `energy_10` (twice the `energy` of a record on the 1–5 scale), `energy_score`
  (the note plus one point per 4 dB of `loudness_peak_lufs` above −8.7 LUFS,
  minus one per 4 dB below), `energy` (level 1 to 5 of the score, with
  bounds at 3.5, 5.5, 6.5 and 7.5),
  `description` and tokens. `latest` is 1 for the most recent
  analysis of each track, whatever its prompt;
- `tags`: the terms, `validated` (from `vocabulary.json`) or `candidate`;
- `analysis_tags`: tag, `intensity` and `raw` word of each analysis;
- `track_tags`: view of `path, category, tag, intensity` over the latest
  analyses.

Example: organic tracks (intensity at least 4), not very ethnic (at most 2),
between 100 and 110 BPM:

```sql
SELECT t.path
FROM tracks t
JOIN analyses a ON a.path = t.path AND a.latest = 1
JOIN track_tags o ON o.path = t.path AND o.tag = 'organic' AND o.intensity >= 4
LEFT JOIN track_tags e ON e.path = t.path AND e.tag = 'ethnic'
WHERE a.bpm BETWEEN 100 AND 110
  AND COALESCE(e.intensity, 0) <= 2;
```

### Vocabulary

`vocabulary.json` (tracked by git, `{}` when empty) groups the free tags of
Astra into terms:

```json
{
  "elements": {
    "terms": [
      {"name": "vocal samples",
       "definition": "Short sampled or chopped voice fragments",
       "aliases": ["vocal sample", "vocal chops", "chopped vocals"]}
    ],
    "dropped": ["hi-hats"]
  }
}
```

Top-level keys are `genres`, `atmosphere`, `movement`, `elements`; a missing
category has no rule, and any other key stops the rebuild. `definition`,
`aliases` and `dropped` are optional. Rules, applied to each tag of each
analysis in its category:

1. The word is normalised: lower-case, trimmed, runs of spaces reduced to one.
   `raw` keeps the normalised word.
2. A word that is the `name` or an alias of a term maps to that term.
3. A word in `dropped` is left out of the database.
4. Any other word becomes a term of its own, `candidate`, without definition.
5. Two tags of one analysis that map to the same term keep the more intense
   one (the first on a tie).
6. A word under two terms, or under a term and in `dropped`, stops the
   rebuild, naming the word and the category.

Every term of `vocabulary.json` is inserted with status `validated`, even
without tracks.

## Export to rekordbox

```bash
uv run export_rekordbox.py [--min-intensity N] [--library DIR] [--rekordbox-db FILE]
```

Every track whose latest analysis is in `library.db` gets My Tags in five
categories, created when missing: `Genre`, `Atmosphere`, `Movement`,
`Elements` and `Energy`.

- A My Tag is on or off, so only the tags of intensity `--min-intensity` or
  more are written (default 4, "a trait that defines the track"). The lower
  intensities stay in `library.db`.
- `Energy` holds `Energy 1` to `Energy 5`, one per track.
- The played instruments (`guitar`, `piano`, `strings`, `plucked strings`,
  `brass`, `woodwinds`, `live instruments`) are written as the single tag
  `Live Instruments`; `library.db` keeps each of them.
- The description of each analysed track is written as its comment, in place
  of the comment it had.
- The tags a track already has in these categories are replaced; its other
  My Tags, genre field and rating are left alone.
- A tag of the four tag categories that no track uses and that is not a term
  of `vocabulary.json` is deleted.
- The script refuses to run while rekordbox is open, and first copies the
  database and its journal files to `backup-<date>-before-export/` next to it.

## Tests

```bash
uv run pytest
```

The tests call neither the OpenAI API nor a rekordbox database.

## License

MIT, see [LICENSE](LICENSE).
