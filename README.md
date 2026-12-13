# astra-tagger

Sends one music track to the OpenAI GPT-6.3 Astra audio model and prints a
Rekordbox-style tag analysis for DJ curation (genres, atmosphere, elements,
set moments, energy 1–5, description).

## Install

```bash
brew install ffmpeg   # needed for .flac, .aif and .aiff tracks
uv sync
cp .env.example .env  # then set OPENAI_API_KEY
```

## Usage

```bash
uv run --env-file .env tag_track.py <audio_file>
```

- Accepted formats: `.wav`, `.mp3`, `.m4a`, `.ogg`, `.webm` are sent as is;
  `.flac`, `.aif`, `.aiff` are converted to mp3 192 kbps in a temporary
  directory first. The original file is never modified.
- The analysis is printed on stdout and written to `out/<file name without extension>.json`
  (an existing file is overwritten).
- `ASTRA_MODEL` selects the model (default `gpt-6.3-astra`; `gpt-6-astra`
  also exists).
- The track must fit in 50 MiB once base64-encoded and last at most 20 minutes.
  Cost: about 1,200 input tokens per minute of audio.

The prompt sent to the model is `prompt.md`; the output format is `schema.json`.
