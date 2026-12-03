"""Lecture de tes goûts : export de données Spotify, ou simple liste d'artistes."""

import json
import math
import zipfile
from collections import Counter
from collections.abc import Iterator
from pathlib import Path

# Fichiers d'écoute des deux exports Spotify : « Données du compte » (StreamingHistory_music_0.json)
# et « Historique de streaming étendu » (Streaming_History_Audio_2020-2023_0.json).
_HISTORY_PREFIXES = ("streaminghistory_music", "streaminghistory", "streaming_history_audio")
# Bibliothèque de l'export « Données du compte » : titres likés et artistes suivis.
_LIBRARY_FILE = "yourlibrary.json"
# En dessous, l'écoute est considérée comme un morceau passé.
MIN_PLAY_MS = 30_000
# Un titre liké est un signal fort : 1 titre ≈ 1 h d'écoute, 10 titres ≈ 100 h (avant le log).
LIKED_WEIGHT = 2.0
FOLLOWED_WEIGHT = 2.0


class SpotifyExportError(ValueError):
    """Export illisible ou sans fichier utile : message destiné à l'utilisateur."""


def _kind(name: str) -> str | None:
    base = Path(name).name.lower()
    if not base.endswith(".json"):
        return None
    if base == _LIBRARY_FILE:
        return "library"
    if base.startswith(_HISTORY_PREFIXES):
        return "history"
    return None


def _iter_files(path: Path) -> Iterator[tuple[str, object]]:
    """(type, contenu JSON) des fichiers utiles, depuis un .zip, un dossier ou un fichier .json."""
    try:
        if path.is_file() and zipfile.is_zipfile(path):
            with zipfile.ZipFile(path) as archive:
                for name in archive.namelist():
                    if kind := _kind(name):
                        yield kind, json.loads(archive.read(name).decode("utf-8"))
        elif path.is_dir():
            for file in path.rglob("*.json"):
                if kind := _kind(file.name):
                    yield kind, json.loads(file.read_text(encoding="utf-8"))
        else:
            content = json.loads(path.read_text(encoding="utf-8"))
            # Fichier isolé : son nom peut avoir changé, on le reconnaît à son contenu.
            yield ("library" if isinstance(content, dict) else "history"), content
    except (UnicodeDecodeError, json.JSONDecodeError, zipfile.BadZipFile) as error:
        raise SpotifyExportError(
            "Fichier illisible : il faut le .zip de l'export Spotify ou l'un de ses .json."
        ) from error
    except OSError as error:
        raise SpotifyExportError(f"Export Spotify illisible : {error}") from error


def load_spotify(path: Path) -> Counter:
    """Poids de chaque artiste d'après un export Spotify : temps d'écoute, titres likés, artistes suivis.

    Chaque source est passée en log, pour que 100 h d'un groupe ne pèsent pas 100 fois plus qu'1 h.
    """
    listened: Counter = Counter()  # ms d'écoute
    liked: Counter = Counter()  # titres likés
    followed: set[str] = set()
    files = 0
    for kind, content in _iter_files(path):
        if kind == "history" and isinstance(content, list):
            files += 1
            for entry in content:
                artist = entry.get("artistName") or entry.get("master_metadata_album_artist_name")
                played = entry.get("msPlayed") or entry.get("ms_played") or 0
                if artist and played >= MIN_PLAY_MS:  # les podcasts n'ont pas d'artiste
                    listened[artist] += played
        elif kind == "library" and isinstance(content, dict):
            files += 1
            for track in content.get("tracks") or []:
                if artist := track.get("artist"):
                    liked[artist] += 1
            for artist in content.get("artists") or []:
                if name := (artist.get("name") if isinstance(artist, dict) else artist):
                    followed.add(name)
    if not files:
        raise SpotifyExportError(
            "Aucun fichier utile dans cet export : il faut StreamingHistory*.json ou YourLibrary.json."
        )

    weights: Counter = Counter()
    for artist, ms in listened.items():
        weights[artist] += math.log1p(ms / 60_000)
    for artist, count in liked.items():
        weights[artist] += LIKED_WEIGHT * math.log1p(count)
    for artist in followed:
        weights[artist] += FOLLOWED_WEIGHT
    return weights


def load_artist_list(path: Path) -> Counter:
    """Liste d'artistes, un par ligne, avec un poids optionnel : « Alice in Chains ; 3 »."""
    weights: Counter = Counter()
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        name, _, weight = line.partition(";")
        weights[name.strip()] += float(weight) if weight.strip() else 1.0
    return weights
