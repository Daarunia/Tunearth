"""Lecture de tes goûts : export de données Spotify, ou simple liste d'artistes."""

import json
import math
import zipfile
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

from .normalize import track_label
from .profile import Dislikes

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
# Mode titres : un titre liké pèse autant que ~20 min d'écoute de ce titre (avant le log).
LIKED_TRACK_WEIGHT = 3.0
# Un titre zappé (moins de MIN_PLAY_MS) au moins autant de fois, et jamais écouté en entier, est rejeté.
MIN_SKIPS = 2


class SpotifyExportError(ValueError):
    """Export illisible ou sans fichier utile : message destiné à l'utilisateur."""


@dataclass
class SpotifyTastes:
    """Ce qu'un export Spotify dit de tes goûts : poids des artistes et des titres aimés, et ce que tu rejettes."""

    weights: Counter = field(default_factory=Counter)
    dislikes: Dislikes = field(default_factory=Dislikes)
    tracks: Counter = field(default_factory=Counter)  # libellé « artiste␟titre » → poids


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


def load_spotify(path: Path) -> SpotifyTastes:
    """Tes goûts d'après un export Spotify.

    Aimés : temps d'écoute, titres likés, artistes suivis, chacun passé en log pour que 100 h d'un groupe ne
    pèsent pas 100 fois plus qu'1 h. Rejetés : titres masqués et artistes bloqués (« Données du compte »),
    titres zappés à répétition sans jamais être écoutés en entier (historique étendu, qui note les zappings).
    """
    listened: Counter = Counter()  # ms d'écoute par artiste
    liked: Counter = Counter()  # titres likés par artiste
    followed: set[str] = set()
    skips: Counter = Counter()  # zappings rapides par (artiste, titre)
    full_plays: Counter = Counter()  # écoutes de plus de MIN_PLAY_MS par (artiste, titre)
    track_ms: Counter = Counter()  # ms d'écoute par (artiste, titre)
    liked_tracks: set[tuple[str, str]] = set()
    dislikes = Dislikes()
    files = 0
    for kind, content in _iter_files(path):
        if kind == "history" and isinstance(content, list):
            files += 1
            for entry in content:
                artist = entry.get("artistName") or entry.get("master_metadata_album_artist_name")
                track = entry.get("trackName") or entry.get("master_metadata_track_name")
                played = entry.get("msPlayed") or entry.get("ms_played") or 0
                if not artist:  # les podcasts n'ont pas d'artiste
                    continue
                if played >= MIN_PLAY_MS:
                    listened[artist] += played
                    if track:
                        full_plays[artist, track] += 1
                        track_ms[artist, track] += played
                # Seul l'historique étendu dit si l'écoute a été zappée : l'autre ne donne que la durée.
                elif track and (entry.get("skipped") is True or entry.get("reason_end") == "fwdbtn"):
                    skips[artist, track] += 1
        elif kind == "library" and isinstance(content, dict):
            files += 1
            for track in content.get("tracks") or []:
                if artist := track.get("artist"):
                    liked[artist] += 1
                    if title := track.get("track"):
                        liked_tracks.add((artist, title))
            for artist in content.get("artists") or []:
                if name := _name(artist):
                    followed.add(name)
            # Titres masqués et artistes bloqués (« Masquer ce titre », « Ne pas lire cet artiste »).
            for track in content.get("bannedTracks") or []:
                if isinstance(track, dict) and track.get("artist") and track.get("track"):
                    dislikes.tracks.append((track["artist"], track["track"]))
            for artist in content.get("bannedArtists") or []:
                if name := _name(artist):
                    dislikes.artists.add(name)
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
    dislikes.tracks.extend(t for t, n in skips.items() if n >= MIN_SKIPS and not full_plays[t])

    tracks: Counter = Counter()
    for (artist, title), ms in track_ms.items():
        tracks[track_label(artist, title)] += math.log1p(ms / 60_000)
    for artist, title in liked_tracks:
        tracks[track_label(artist, title)] += LIKED_TRACK_WEIGHT
    return SpotifyTastes(weights, dislikes, tracks)


def _name(artist) -> str | None:
    return (artist.get("name") or artist.get("artist")) if isinstance(artist, dict) else artist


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
