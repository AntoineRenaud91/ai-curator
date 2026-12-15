# astra-tagger — design

## But

Script en ligne de commande qui analyse un morceau de musique et produit des tags, à la manière de Rekordbox, pour de la curation DJ. Contexte du DJ : surtout downtempo et house, un peu de techno.

L'analyse a deux parties :
- des mesures locales et déterministes (BPM, tonalité, loudness) faites avec essentia ;
- une écoute par le modèle audio OpenAI GPT-6.3 Astra, qui produit les tags et peut corriger le BPM d'un facteur 2.

Le script analyse un morceau et s'arrête là. Il ne génère pas de playlists : elles seront construites plus tard à partir des analyses produites.

## Périmètre

- Un fichier audio par exécution. Pas de traitement par lot.
- Tags libres : Astra propose ses propres tags. Le prompt donne des exemples, mais aucun vocabulaire imposé.
- Tags saillants seulement : un trait n'est tagué que s'il définit le morceau. Une catégorie peut rester vide.

## Structure

Dossier `/Users/arenaud/Perso/astra-tagger/` :

| Fichier | Rôle |
|---|---|
| `pyproject.toml` | Projet `uv`, Python ≥ 3.14 (essentia ne publie des wheels que pour cp314). Dépendances : `openai`, `essentia`. Dev : `ruff`, `basedpyright` (strict). |
| `tag_track.py` | Le script. |
| `prompt.md` | Pré-prompt envoyé en `instructions`, en anglais. |
| `schema.json` | JSON schema de la réponse d'Astra. |
| `typings/essentia/` | Stubs écrits à la main pour basedpyright strict. |
| `.env.example` | `OPENAI_API_KEY=` vide, avec un commentaire (où créer la clé). |
| `.env` | Ignoré par git, rempli par le human. Lu par le script au démarrage ; une variable déjà définie dans l'environnement l'emporte. |
| `out/` | Ignoré par git. Analyses produites. |
| `logs/` | Ignoré par git. `tag_track.log`. |
| `README.md` | Installation (`brew install ffmpeg`, `.env`) et usage. |

## Usage

```bash
uv run tag_track.py <fichier_audio> [--full | --clip N [--start S]]
```

| Mode | Audio envoyé à Astra |
|---|---|
| défaut | 2 ou 3 extraits de 16 mesures choisis automatiquement (voir Extraits). |
| `--full` | Le morceau entier. |
| `--clip N` | N secondes, centrées sur le milieu du morceau, ou à partir de `--start S`. |

`--full` et `--clip` s'excluent. `--start` exige `--clip`.

Variable optionnelle `ASTRA_MODEL` (défaut `gpt-6.3-astra`).

## Mesures locales

Faites par essentia sur tout le morceau, quel que soit le mode :

| Mesure | Méthode |
|---|---|
| BPM et positions des beats | `RhythmExtractor2013(method="multifeature")`. |
| Tonalité | `KeyExtractor(profileType="edma")`, profil réglé pour la musique électronique ; convertie en notation Camelot (dièses et bémols acceptés). |
| Loudness intégrée | `LoudnessEBUR128`, en LUFS. |
| Loudness peak | Maximum de la moyenne glissante, en puissance, de la loudness short-term (pas 0,1 s) sur 8 mesures au BPM mesuré. |

## Extraits

Mode par défaut. Longueur d'un extrait : 16 mesures au BPM mesuré, soit `round(16 × 4 × 60 / BPM)` secondes.

1. Intensité par seconde = z-score de la loudness short-term + z-score de l'énergie sous 150 Hz (en dB). Un break sans kick ni basse a une intensité basse même si les nappes restent fortes.
2. Moyenne glissante de l'intensité sur la longueur d'un extrait.
3. Choix des fenêtres, sans chevauchement :
   - `loudest section` : maximum entre 10 % et 90 % du morceau ;
   - `quietest section` : minimum entre 20 % et 80 % ;
   - `typical section` : pour un morceau d'au moins 300 s, fenêtre la plus proche de la médiane, entre 10 % et 90 %.
4. Chaque début est calé sur le beat le plus proche. Les extraits sont triés par ordre chronologique.

Les marges évitent l'intro et l'outro, calmes dans presque tous les morceaux DJ.

## Message envoyé à Astra

Un message `user` qui alterne textes et audios :
- défaut : `Measured tempo: X BPM. You hear N excerpts of a m:ss track.`, puis pour chaque extrait `Excerpt k: <rôle>, m:ss-m:ss.` suivi de son audio ;
- `--full` : `Measured tempo: X BPM. You hear the whole track.` puis l'audio ;
- `--clip` : `Measured tempo: X BPM. You hear a N s excerpt.` puis l'audio.

## Prompt (`prompt.md`)

En anglais. Contient :
- le rôle : assistant de curation pour un DJ, à la manière de Rekordbox ;
- la consigne de proposer librement des tags à partir de ce qu'il entend, les exemples n'étant que des exemples ;
- la consigne de saillance : ne taguer que les traits qui définissent le morceau ; reverb, delay, hi-hats ou kick 4/4 seulement s'ils sont inhabituellement présents ; préférer peu de tags certains ;
- chaque catégorie avec ses exemples ;
- la lecture des extraits : choisis par loudness et énergie dans les basses, avec leur rôle ; taguer le morceau entier à partir d'eux ;
- le tempo mesuré et la règle de `bpm_factor` : ne le changer que si l'erreur est nette ;
- l'échelle d'énergie de 1 à 5, fondée sur la loudness et la puissance du kick et de la basse, pas sur le BPM.

## Sortie

Réponse d'Astra conforme à `schema.json` (tous les champs requis, `additionalProperties: false`) :

| Champ | Type | Contenu |
|---|---|---|
| `bpm_factor` | 0.5, 1 ou 2 | Correction du BPM mesuré (demi ou double tempo). |
| `genres` | liste de chaînes | Genre et sous-genres (ex. `downtempo`, `tech house`, `deep house`, `minimal`, `organica`). |
| `atmosphere` | liste de chaînes | Caractère sonore (ex. `dark`, `sunny`, `jazzy`, `mellow`, `lush`, `organic`, `percussive`, `hypnotic`). |
| `movement` | liste de chaînes | Façon dont le morceau fait bouger et danser (ex. `groovy`, `punchy`, `bouncy`, `rolling`, `driving`, `floaty`). |
| `elements` | liste de chaînes | Éléments marquants (ex. `vocals`, `brass`, `saxophone`, `latin percussions`). |
| `energy` | entier 1–5 | Énergie perçue. 1 = délicat ; 5 = kick et basse massifs. |
| `description` | chaîne | 2 à 3 phrases. |

Le script met les tags en minuscules et assemble le JSON final, dans cet ordre :
`bpm` (BPM mesuré × `bpm_factor`, arrondi à 0,1), `bpm_measured`, `key`, `camelot`, `loudness_lufs`, `loudness_peak_lufs`, `excerpts` (mode par défaut seulement : `role`, `start`, `end` en `m:ss`), puis les champs d'Astra sans `bpm_factor`.

Le JSON est affiché sur stdout et écrit dans `out/<nom du fichier sans extension>.json` (écrase un fichier existant).

## Déroulé de `tag_track.py`

1. Charger `.env`, vérifier que `OPENAI_API_KEY` est définie, que le fichier existe et que son extension est gérée.
2. Mesurer le morceau (voir Mesures locales) et choisir les extraits.
3. Préparer l'audio dans un dossier temporaire supprimé à la fin ; le fichier d'origine n'est jamais modifié :
   - extraits et `--clip` : découpés par `ffmpeg` en mp3 192 kbps ;
   - `--full` : `.wav`, `.mp3`, `.m4a`, `.ogg`, `.webm` envoyés tels quels s'ils tiennent dans 50 MiB en base64 ; sinon, et pour `.flac`, `.aif`, `.aiff`, convertis en mp3 192 kbps.
4. Encoder chaque audio en data URL base64 avec son type MIME (au plus 50 MiB chacun).
5. Appeler la Responses API :
   - `model` = `ASTRA_MODEL` ;
   - `instructions` = contenu de `prompt.md` ;
   - `input` = le message décrit plus haut, items `input_text` et `input_audio` ;
   - `text.format` = `{"type": "json_schema", "name": "track_analysis", "schema": <schema.json>, "strict": true}` ;
   - aucune nouvelle tentative (`max_retries=0`).
6. Parser `response.output_text`, assembler la sortie, l'afficher et l'écrire dans `out/`.

## Journal

Chaque étape est chronométrée et journalisée sur stderr et dans `logs/tag_track.log`, une ligne par étape : `<fichier> | <étape> | <durée> s`. Étapes : `measure`, `prepare audio`, `encode`, `astra`, `total`.

## Erreurs

Message clair sur stderr et code de sortie non nul, sans nouvelle tentative, pour :
- `OPENAI_API_KEY` absente ;
- fichier introuvable ;
- extension non gérée (message listant les extensions acceptées) ;
- fichier illisible par essentia ;
- `ffmpeg` ou `ffprobe` introuvable alors qu'il est nécessaire (message : `brew install ffmpeg`) ;
- échec de `ffmpeg` ou de `ffprobe` (sortie d'erreur affichée) ;
- fichier trop gros pour la data URL ;
- erreur de l'API OpenAI (message de l'API affiché) ;
- réponse non parsable en JSON.

## Vérification

Pas de framework de tests. `uv run ruff check`, `uv run ruff format` et `uv run basedpyright` après chaque changement. Validation manuelle sur quelques morceaux de la bibliothèque, dans les trois modes : JSON valide affiché et écrit dans `out/`, extraits cohérents avec le morceau, fichier d'origine intact.

## Coût

Mesuré sur les essais réels : environ 0,024 $ fixes par appel (prompt et sortie) + 0,0096 $ par minute d'audio envoyée. En mode par défaut, un morceau coûte environ 0,04 $ et prend environ 17 s.

## Contraintes API (doc OpenAI, décembre 2026)

- Modèle : `gpt-6.3-astra`, seul modèle audio de la Responses API.
- Formats : wav, mp3, m4a, webm, ogg, pcm. Pas de FLAC ni d'AIFF.
- Plusieurs items `input_audio` sont acceptés dans un même message.
- Sorties structurées (`json_schema` strict) acceptées avec de l'audio.
- 20 min max par enregistrement ; 50 MiB max en data URL ; 64 MiB d'audio décodé par requête.
- Tarif : 8 $/M tokens d'entrée, 40 $/M tokens de sortie ; ~1 200 tokens d'entrée par minute d'audio.
