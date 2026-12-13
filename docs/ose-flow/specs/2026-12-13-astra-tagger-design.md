# astra-tagger — design

## But

Script en ligne de commande qui envoie un morceau de musique au modèle audio OpenAI GPT-6.3 Astra et produit une analyse en tags, à la manière de Rekordbox, pour de la curation DJ. Contexte du DJ : surtout downtempo et house, un peu de techno.

Le script analyse un morceau et s'arrête là. Il ne génère pas de playlists : elles seront construites plus tard à partir des analyses produites.

## Périmètre

- Un fichier audio par exécution. Pas de traitement par lot.
- Tags libres : Astra propose ses propres tags. Le prompt donne des exemples, mais aucun vocabulaire imposé.

## Structure

Dossier `/Users/arenaud/Perso/astra-tagger/` :

| Fichier | Rôle |
|---|---|
| `pyproject.toml` | Projet `uv`, Python ≥ 3.12, une seule dépendance : `openai` (validée par le human). |
| `tag_track.py` | Le script (~100 lignes). |
| `prompt.md` | Pré-prompt envoyé en `instructions`. |
| `schema.json` | JSON schema de la sortie. |
| `.env.example` | `OPENAI_API_KEY=` vide, avec un commentaire (où créer la clé). |
| `.env` | Ignoré par git, rempli par le human. |
| `out/` | Ignoré par git. Analyses produites. |
| `.gitignore` | `.env`, `out/`, `.venv/`, `__pycache__/`. |
| `README.md` | Installation (`brew install ffmpeg`, `.env`) et usage. |

## Usage

```bash
uv run --env-file .env tag_track.py <fichier_audio>
```

Variable optionnelle `ASTRA_MODEL` (défaut `gpt-6.3-astra`) : la doc OpenAI mentionne aussi `gpt-6-astra`.

## Sortie

Objet JSON conforme à `schema.json` (tous les champs requis, `additionalProperties: false`) :

| Champ | Type | Contenu |
|---|---|---|
| `genres` | liste de chaînes | Genre et sous-genres, plusieurs possibles (ex. `downtempo`, `organic house`). |
| `atmosphere` | liste de chaînes | Ambiance (ex. `hypnotique`, `dark`, `solaire`, `jazzy`, `mellow`, `nappeux`, `groovy`, `percussif`, `organique`). |
| `elements` | liste de chaînes | Éléments marquants (ex. `voix féminine`, `saxophone`, `field recordings`). |
| `set_moments` | liste de chaînes | Moments de set (ex. `opening`, `warm-up`, `peak time`, `closing`, `after`, `chill afternoon`). |
| `energy` | entier 1–5 | Énergie perçue : loudness générale, puissance du kick et de la basse. Pas le BPM. 1 = délicat, doux ; 5 = kick et basse massifs, très fort. |
| `energy_reason` | chaîne | Une phrase qui justifie la note d'énergie. |
| `description` | chaîne | 2 à 3 phrases de description du morceau. |

Tags en minuscules. Le JSON est affiché sur stdout et écrit dans `out/<nom du fichier sans extension>.json` (écrase un fichier existant).

## Prompt (`prompt.md`)

Contient :
- le rôle : assistant de curation pour un DJ downtempo / house / un peu de techno ;
- la consigne d'écouter le morceau et de proposer librement les tags qu'il juge pertinents dans chaque catégorie, les exemples n'étant que des exemples ;
- la définition de chaque catégorie avec les exemples ci-dessus ;
- la définition de l'échelle d'énergie (indépendante du BPM) ;
- la langue des tags : le prompt demande des termes courants dans le milieu DJ (anglais ou français selon l'usage, ex. `peak time`, `nappeux`).

## Déroulé de `tag_track.py`

1. Vérifier que `OPENAI_API_KEY` est définie.
2. Vérifier que le fichier existe.
3. Selon l'extension (insensible à la casse) :
   - `.wav`, `.mp3`, `.m4a`, `.ogg`, `.webm` : envoyés tels quels ;
   - `.flac`, `.aif`, `.aiff` : convertis en mp3 192 kbps par `ffmpeg` (`subprocess`) dans un dossier temporaire supprimé à la fin ; le fichier d'origine n'est jamais modifié ;
   - autre extension : erreur.
4. Vérifier que le fichier envoyé fait au plus 50 MiB une fois encodé en base64 (limite des data URL).
5. Encoder en base64 et construire la data URL avec le type MIME du format (`audio/wav`, `audio/mpeg`, `audio/mp4`, `audio/ogg`, `audio/webm`).
6. Appeler la Responses API :
   - `model` = `ASTRA_MODEL` ;
   - `instructions` = contenu de `prompt.md` ;
   - `input` = un message `user` contenant un item `{"type": "input_audio", "audio_url": <data URL>}` ;
   - `text.format` = `{"type": "json_schema", "name": "track_analysis", "schema": <schema.json>, "strict": true}`.
7. Parser `response.output_text` en JSON, l'écrire indenté (UTF-8, `ensure_ascii=False`) sur stdout et dans `out/`.

## Repli si `text.format` est refusé avec l'audio

La doc audio ne confirme pas le support des sorties structurées. Si le premier essai réel montre que l'API refuse `text.format` avec un `input_audio`, retirer `text.format`, ajouter au prompt le schéma attendu et la consigne de ne répondre qu'en JSON, puis valider la réponse avec `json.loads` (erreur claire si invalide). Ce choix se fait pendant l'implémentation, sur la base de l'essai.

## Erreurs

Message clair sur stderr et code de sortie non nul, sans nouvelle tentative, pour :
- `OPENAI_API_KEY` absente ;
- fichier introuvable ;
- extension non gérée (message listant les extensions acceptées) ;
- `ffmpeg` introuvable alors qu'une conversion est nécessaire (message : `brew install ffmpeg`) ;
- échec de la conversion `ffmpeg` (sortie d'erreur affichée) ;
- fichier trop gros pour la data URL ;
- erreur de l'API OpenAI (message de l'API affiché) ;
- réponse non parsable en JSON.

## Vérification

Pas de framework de tests. Validation manuelle :
1. un morceau `.mp3` → JSON valide affiché et écrit dans `out/` ;
2. un morceau `.flac` ou `.aiff` → conversion puis même résultat, fichier d'origine intact ;
3. une extension non gérée et une clé absente → messages d'erreur attendus.

## Contraintes API (doc OpenAI, décembre 2026)

- Modèle : `gpt-6.3-astra`, seul modèle audio de la Responses API.
- Formats : wav, mp3, m4a, webm, ogg, pcm. Pas de FLAC ni d'AIFF.
- 20 min max par enregistrement ; 50 MiB max en data URL ; 64 MiB d'audio décodé par requête.
- Coût : ~1 200 tokens d'entrée facturés par minute d'audio.
