# astra-tagger

Sends one music track to the OpenAI GPT-6.3 Astra audio model and prints a
Rekordbox-style tag analysis for DJ curation (genres, atmosphere, elements,
set moments, energy 1–5, description).

## Install

```bash
brew install ffmpeg   # needed for .flac, .aif, .aiff and oversized tracks
uv sync
cp .env.example .env  # then set OPENAI_API_KEY
```

## Usage

```bash
uv run tag_track.py <audio_file> [--clip N] [--start S]
```

- The script loads `.env` from its own folder; a variable already set in the
  shell takes precedence.
- `--clip N` sends only N seconds of the track, converted to mp3. The excerpt
  is taken from the middle of the track (a DJ intro is often drums only);
  `--start S` starts it at S seconds instead. A short clip keeps the cost low.
- Accepted formats: `.wav`, `.mp3`, `.m4a`, `.ogg`, `.webm` are sent as is
  when they fit the 50 MiB limit below; `.flac`, `.aif`, `.aiff`, and any
  file over that limit (a full-length WAV, for instance), are converted to mp3
  192 kbps in a temporary directory first. The original file is never modified.
- The analysis is printed on stdout and written to `out/<file name without extension>.json`
  (an existing file is overwritten).
- `ASTRA_MODEL` selects the model (default `gpt-6.3-astra`; `gpt-6-astra`
  also exists).
- The file sent must fit in 50 MiB once base64-encoded; the API also caps a
  track at 20 minutes.
  Cost: about 1,200 input tokens per minute of audio.

The prompt sent to the model is `prompt.md`; the output format is `schema.json`.
