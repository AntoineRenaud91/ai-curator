# Calibration du vocabulaire sur la bibliothèque — design

## But

Analyser une centaine de morceaux de la bibliothèque DJ avec des tags libres pondérés, les ranger dans une base interrogeable, puis consolider ces tags en un vocabulaire limité. La base sert à préparer des sets, par exemple : morceaux organiques mais peu ethniques entre 100 et 110 BPM, puis morceaux driving, hypnotiques, mellow.

Chaque analyse ne voit qu'un morceau : sans vocabulaire commun, les tags divergent (44 éléments différents pour 11 morceaux lors d'un essai). Ce sous-projet produit ce vocabulaire à partir de vraies analyses.

## Périmètre

Dans le périmètre :
- analyse par lots, résultats bruts dans un fichier unique ;
- base SQLite dérivée, avec intensité de 1 à 5 par tag ;
- fichier de vocabulaire (termes, définitions, synonymes, termes écartés) rempli en session avec le human ;
- mesure de la stabilité d'Astra sur 10 morceaux analysés deux fois.

Hors périmètre (sous-projet 2, avec sa propre spec) :
- envoyer le vocabulaire à Astra pour guider les analyses, et la règle d'ajout d'un terme nouveau ;
- écrire dans rekordbox (My Tags, noms des tags d'énergie) ;
- consolidation automatisée par un modèle de texte ;
- nettoyage des lignes remplacées de `analyses.jsonl`.

rekordbox est lu, jamais écrit : les My Tags déjà présents dans rekordbox restent tels quels. Les fichiers JSON du dossier `out/` ne sont pas importés, leur format est différent.

## Emplacements

Dossier de la bibliothèque (`/Volumes/TonioDrive/Plutonio's Tracks/`, disque exFAT) :

| Fichier | Rôle |
|---|---|
| `analyses.jsonl` | Résultats bruts, une ligne par analyse. Ajout seulement : aucune ligne n'est modifiée ni supprimée. |
| `library.db` | Base SQLite dérivée, reconstruite entièrement à chaque exécution de `build_library.py`. |

Dépôt `astra-tagger` :

| Fichier | Rôle |
|---|---|
| `tag_track.py` | Analyse un morceau (mesures locales, puis Astra). |
| `tag_library.py` | Analyse un lot et ajoute les lignes à `analyses.jsonl`. |
| `build_library.py` | Reconstruit `library.db` depuis rekordbox, `analyses.jsonl` et `vocabulary.json`. |
| `vocabulary.json` | Vocabulaire consolidé, suivi par git. Contenu initial : `{}`. |
| `prompt.md`, `schema.json` | Consignes et format de réponse d'Astra. |
| `tests/` | Tests pytest. |

Configuration :
- dossier de la bibliothèque : variable `ASTRA_LIBRARY` (chargée comme `OPENAI_API_KEY`, documentée dans le fichier d'exemple de configuration), remplacée par l'option `--library` ;
- base rekordbox : option `--rekordbox-db`, par défaut `~/Library/Pioneer/rekordbox/master.db`.

Dépendances ajoutées, acceptées par le human : `pyrekordbox` (projet), `pytest` (groupe dev).

## Lecture de rekordbox

- Ouvrir avec `pyrekordbox.masterdb.MasterDatabase(path=<base>)` : sans `path`, pyrekordbox cherche l'application rekordbox, absente de cette machine, et échoue.
- Ne jamais appeler `commit`.
- Un morceau = une ligne `DjmdContent`. Champs lus : `ID`, `FolderPath`, `ArtistName`, `Title`, `AlbumName`, `LabelName`, `BPM` (centièmes de BPM, à diviser par 100), `KeyName`, `Length` (secondes), `StockDate`.
- Le chemin stocké est `FolderPath` relatif au dossier de la bibliothèque (`aiff/Stavroz - Para Rio.aiff`). Un morceau situé hors de ce dossier est ignoré avec un avertissement.
- L'accès à pyrekordbox est isolé dans une seule fonction, partagée par `tag_library.py` et `build_library.py`.

## Analyse d'un morceau (`tag_track.py`)

### Mesures locales

Aux mesures existantes s'ajoutent :
- `loudness_break_lufs` : loudness de l'extrait « quietest section », moyennée en puissance comme `loudness_peak_lufs` ; `null` quand cet extrait n'existe pas ;
- `low_peak_db` : puissance moyenne sous 150 Hz sur l'extrait « loudest section », en dB (`10·log10`) ;
- `duration` : durée en secondes.

### Réponse d'Astra (`schema.json`)

- `bpm_factor` : inchangé.
- `energy` : entier de 1 à 5, obligatoire.
- `genres`, `atmosphere`, `movement`, `elements` : tableaux d'objets `{"tag": chaîne, "intensity": entier de 1 à 5}`.
- `description` : 2 à 3 phrases.

Les tags sont libres ; le prompt les demande en anglais et en minuscules. La réponse est conservée telle qu'Astra la renvoie : `tag_track.py` ne modifie, ne retire ni ne tronque aucun tag. La normalisation se fait à la reconstruction de la base.

### Consignes (`prompt.md`)

Le prompt ne contient aucune liste d'exemples de tags et ne demande plus de se limiter aux traits qui définissent le morceau : l'intensité porte cette information. Il demande 6 tags au plus par catégorie.

Échelle d'intensité :

| Intensité | Sens |
|---|---|
| 1 | Une trace, à peine perceptible |
| 2 | Présent mais secondaire |
| 3 | Nettement présent |
| 4 | Un trait qui définit le morceau |
| 5 | Dominant, la première chose qu'on citerait |

Pour un genre, l'intensité dit à quel point le morceau appartient à ce genre.

Catégories :
- `genres` : le ou les genres auxquels le morceau appartient.
- `atmosphere` : le caractère des sons et l'ambiance qu'ils installent (timbre, couleur, émotion, origine acoustique ou culturelle des sons).
- `movement` : uniquement le groove des percussions et de la basse, la façon dont le rythme est construit (droit ou swingué, sur le temps ou à contretemps, linéaire ou cassé, façonné ou non par l'écho et la réverbération). L'énergie n'en fait pas partie.
- `elements` : les instruments, voix et sons au premier plan ; l'intensité dit à quel point ils sont devant. Un son présent dans presque tous les morceaux (kick, charleys) n'est cité que s'il ressort.

Énergie, indépendante du BPM et jugée surtout sur les basses :

| Niveau | Définition |
|---|---|
| 1 | Pas de beat, très léger, ambient |
| 2 | Beat léger, basses discrètes |
| 3 | Groove installé, basses présentes sans peser |
| 4 | Kick et basses puissants, ça pousse à danser |
| 5 | Ça tape fort, basses intenses, envie de piétiner |

Les sections « What you hear » et « Measured tempo » du prompt sont conservées.

### Interface

- `tag_track.py` expose une fonction qui analyse un morceau et renvoie le résultat. Un échec (fichier illisible, erreur ou refus d'Astra) lève une exception ; la ligne de commande la transforme en message d'erreur et code de sortie non nul.
- En ligne de commande (`tag_track.py <fichier> [--full | --clip N [--start S]]`), le résultat est affiché sur la sortie standard et aucun fichier n'est écrit. Le dossier `out/` n'est plus utilisé.

## Format de `analyses.jsonl`

Une ligne JSON par analyse, en UTF-8 :

```json
{"path": "aiff/Stavroz - Para Rio.aiff", "analysed_at": "2026-12-19T14:03:11+01:00", "model": "gpt-6.3-astra", "prompt_hash": "3fa9c1d2e4b7", "usage": {"input_tokens": 5120, "output_tokens": 480}, "measures": {"bpm": 90.0, "key": "Ab minor", "camelot": "1A", "loudness_lufs": -11.8, "loudness_peak_lufs": -10.2, "loudness_break_lufs": -14.6, "low_peak_db": -21.3, "duration": 226.0}, "excerpts": [{"role": "quietest section", "start": 66.0, "end": 109.0}], "astra": {"bpm_factor": 1, "energy": 3, "genres": [{"tag": "downtempo", "intensity": 5}], "atmosphere": [], "movement": [], "elements": [], "description": "…"}}
```

- `prompt_hash` : 12 premiers caractères hexadécimaux du SHA-256 de `prompt.md` suivi de `schema.json`.
- `usage` : tokens d'entrée et de sortie rapportés par l'API.
- `excerpts` : début et fin en secondes.
- À la lecture, une dernière ligne qui n'est pas du JSON valide est ignorée.

## Lot (`tag_library.py`)

```
tag_library.py [--count N] [--repeat N] [--jobs J] [--library DIR] [--rekordbox-db FILE]
```

- Un morceau est « analysé » s'il a une ligne dont `prompt_hash` et `model` sont ceux en cours.
- `--count N` : tire N morceaux au hasard parmi les morceaux non analysés.
- `--repeat N` : tire N morceaux au hasard parmi les morceaux analysés et les analyse une fois de plus.
- Au moins une des deux options est requise ; elles se cumulent.
- `--jobs J` : analyses en parallèle, 4 par défaut.
- Seul le processus du lot écrit dans `analyses.jsonl` : il ajoute une ligne à la fin de chaque analyse réussie et vide le tampon aussitôt. exFAT ne garantit pas les écritures simultanées.
- Bilan affiché en fin de lot : nombre de morceaux analysés, ignorés (avec la raison), en échec.

| Situation | Comportement |
|---|---|
| Dossier de la bibliothèque ou base rekordbox introuvable | Arrêt immédiat, message nommant le chemin |
| Fichier audio introuvable | Morceau ignoré, cité dans le bilan |
| `Length` > 1 200 s (limite de 20 min de l'API) | Morceau ignoré, cité dans le bilan |
| Erreur ou refus d'Astra | Écrit dans `logs/`, aucune ligne ajoutée, le lot continue |
| Interruption | Les lignes déjà écrites sont conservées |

## Base (`build_library.py`)

```
build_library.py [--library DIR] [--rekordbox-db FILE]
```

La base est écrite dans un fichier temporaire du même dossier, puis remplace `library.db`. Deux exécutions sur les mêmes entrées donnent le même contenu.

```sql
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
  low_peak_db REAL, energy INTEGER NOT NULL, description TEXT,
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
```

- `tracks` : tous les morceaux de rekordbox situés dans le dossier, analysés ou non.
- `analyses` : toutes les lignes de `analyses.jsonl`. `id` est le numéro de la ligne. `bpm_measured` est la mesure locale, `bpm` cette mesure multipliée par `bpm_factor`. `latest` vaut 1 pour la ligne dont `analysed_at` est le plus récent pour ce morceau, quel que soit le `prompt_hash`, 0 sinon ; à date égale, la ligne de numéro le plus élevé l'emporte. Une ligne dont le `path` n'est pas dans `tracks` est ignorée avec un avertissement.
- Toutes les analyses sont chargées, pas seulement la plus récente, pour comparer deux passages d'un même morceau.

### Vocabulaire (`vocabulary.json`)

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

Clés de premier niveau : `genres`, `atmosphere`, `movement`, `elements`. Une catégorie absente n'a aucune règle.

Règles, appliquées à chaque tag de chaque analyse, dans sa catégorie :
1. Le mot d'Astra est normalisé : minuscules, espaces de début et de fin retirés, espaces multiples réduits à un. `raw` garde ce mot normalisé.
2. S'il est le `name` ou un des `aliases` d'un terme, il est rattaché à ce terme.
3. S'il est dans `dropped`, il n'entre pas dans la base.
4. Sinon il devient un terme à part entière, de statut `candidate`, sans définition.
5. Si deux tags d'une même analyse aboutissent au même terme, on garde celui d'intensité la plus haute (son `intensity` et son `raw`).
6. Si un même mot figure sous deux termes, ou à la fois sous un terme et dans `dropped`, la reconstruction s'arrête en nommant le mot et la catégorie.

Tous les termes de `vocabulary.json` sont insérés dans `tags` avec le statut `validated`, même sans morceau associé.

## Déroulé du sous-projet

1. `tag_library.py --count 3`, vérification des lignes, puis `--count 97`.
2. `tag_library.py --repeat 10`.
3. `build_library.py`.
4. En session : mesure de la stabilité sur les 10 morceaux répétés (part de tags communs, écart moyen d'intensité sur les tags communs, écart d'énergie).
5. En session : Claude propose les regroupements dans `vocabulary.json` à partir des tags candidats et de leurs fréquences ; le human les relit ; `build_library.py` reconstruit la base.
6. En session : requêtes du set (organique d'intensité ≥ 4 et ethnique ≤ 2 entre 100 et 110 BPM ; puis driving, hypnotique, mellow) ; le human juge si les listes sont plausibles.

Terminé quand : 100 morceaux analysés, vocabulaire consolidé et relu par le human, stabilité mesurée, requêtes du set jugées plausibles.

## Vérification

- `ruff` et `basedpyright` strict passent.
- Tests pytest, sans appel à l'API ni à rekordbox :
  - les six règles de vocabulaire, y compris l'arrêt sur conflit ;
  - la lecture de `analyses.jsonl` avec une dernière ligne tronquée ;
  - le choix de la ligne `latest` ;
  - deux reconstructions de suite donnent le même contenu.
- Essai réel sur 3 morceaux avant le lot de 97.

## Documentation

`README.md` et la spec `2026-12-13-astra-tagger-design.md` sont mis à jour pour décrire l'état du projet : tags pondérés, sortie de `tag_track.py`, lot, base, vocabulaire.
