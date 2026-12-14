# astra-tagger

Sends one music track to the OpenAI GPT-6.3 Astra audio model and prints a
Rekordbox-style tag analysis for DJ curation (genres, atmosphere,
movement, elements, energy 1–5, description).

## Install

```bash
brew install ffmpeg   # needed for .flac, .aif, .aiff and oversized tracks
uv sync               # Python 3.14: essentia only ships wheels for it
cp .env.example .env  # then set OPENAI_API_KEY
```

## Usage

```bash
uv run tag_track.py <audio_file> [--full | --clip N [--start S]]
```

- The script loads `.env` from its own folder; a variable already set in the
  shell takes precedence.
- By default the script sends a few excerpts of 16 bars each, picked
  deterministically from the whole track by short-term loudness and energy
  below 150 Hz: the loudest section, the quietest section between 20 % and
  80 % of the track (usually the breakdown) and, from 5 minutes, a typical
  section. Excerpts stay clear of the intro and outro, never overlap and start
  on a beat. Each one is sent with its role and position; their times are
  listed under `excerpts` in the JSON output.
- `--full` sends the whole track instead.
- `--clip N` sends only N seconds of the track, converted to mp3. The excerpt
  is taken from the middle of the track (a DJ intro is often drums only);
  `--start S` starts it at S seconds instead. A short clip keeps the cost low.
- Accepted formats: `.wav`, `.mp3`, `.m4a`, `.ogg`, `.webm` are sent as is
  when they fit the 50 MiB limit below; `.flac`, `.aif`, `.aiff`, and any
  file over that limit (a full-length WAV, for instance), are converted to mp3
  192 kbps in a temporary directory first. The original file is never modified.
- Before calling the model, the script measures the BPM, key and integrated
  loudness of the whole track locally with essentia (deterministic: the same
  file always gives the same values). The BPM is sent to the model with the
  audio to help it place the genre; the model may only halve or double it
  (`bpm_factor`). `bpm`, `bpm_measured`, `key`, `camelot` (Camelot wheel,
  e.g. `4A`), `loudness_lufs` (integrated loudness) and `loudness_peak_lufs`
  (loudness of the loudest 8 bars) are added at the top of the JSON output.
- The duration of each step (measure, prepare audio, encode, astra, total) is printed on stderr and appended to `logs/tag_track.log`.
- The analysis is printed on stdout and written to `out/<file name without extension>.json`
  (an existing file is overwritten).
- `ASTRA_MODEL` selects the model (default `gpt-6.3-astra`; `gpt-6-astra`
  also exists).
- The file sent must fit in 50 MiB once base64-encoded; the API also caps a
  track at 20 minutes.
  Cost: about 1,200 input tokens per minute of audio.

The prompt sent to the model is `prompt.md`; the output format is `schema.json`.
