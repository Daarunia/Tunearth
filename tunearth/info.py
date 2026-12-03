"""Infos d'un artiste pour l'interface : photo et extrait (Deezer), genres (MusicBrainz).

Les deux API sont publiques et sans clé. Les réponses sont gardées dans data/cache/ : MusicBrainz limite
à une requête par seconde, et un artiste déjà vu ne coûte plus rien. Seuls les liens d'extraits Deezer,
signés et périssables, sont redemandés après quelques minutes.
"""

import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from .download import USER_AGENT
from .normalize import artist_key, title_key, track_key, track_label

DEEZER = "https://api.deezer.com"
MUSICBRAINZ = "https://musicbrainz.org/ws/2"
MB_INTERVAL = 1.1  # secondes entre deux appels MusicBrainz (règle : 1 par seconde)
MB_RETRIES = 3
PREVIEW_TTL = 15 * 60
MAX_GENRES = 4


class JsonCache:
    """Dictionnaire persistant dans un fichier JSON, écrit à chaque ajout."""

    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()
        try:
            self._data = json.loads(path.read_text(encoding="utf-8"))
        except OSError, json.JSONDecodeError:
            self._data = {}

    def __contains__(self, key: str) -> bool:
        return key in self._data

    def get(self, key: str):
        return self._data.get(key)

    def set(self, key: str, value) -> None:
        with self._lock:
            self._data[key] = value
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._data, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self.path)


def _get_json(url: str) -> dict:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.loads(response.read().decode("utf-8"))


def _lucene_phrase(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


class ArtistInfo:
    def __init__(self, cache_dir: Path, fetch=_get_json):
        self._fetch = fetch
        self._deezer = JsonCache(cache_dir / "deezer.json")
        self._deezer_tracks = JsonCache(cache_dir / "deezer_tracks.json")
        self._track_previews: dict[int, tuple[float, str | None]] = {}
        self._musicbrainz = JsonCache(cache_dir / "musicbrainz.json")
        self._previews: dict[int, tuple[float, dict | None]] = {}
        self._mb_lock = threading.Lock()
        self._mb_last = 0.0

    def deezer_info(self, name: str) -> dict:
        """Photo, fans et extrait : rapide, sans limite de débit. Champs à None si introuvable."""
        deezer = self.deezer_artist(name)
        return {
            "picture": deezer and deezer["picture"],
            "fans": deezer and deezer["fans"],
            "deezer": deezer and deezer["link"],
            "preview": self.preview(deezer["id"]) if deezer else None,
        }

    def musicbrainz_info(self, name: str) -> dict:
        """Genres et pays : lent la première fois (une requête par seconde), puis en cache."""
        mb = self.musicbrainz_artist(name)
        return {
            "genres": mb["genres"] if mb else [],
            "musicbrainz": f"https://musicbrainz.org/artist/{mb['id']}" if mb else None,
            "country": mb and mb.get("country"),
        }

    def deezer_artist(self, name: str) -> dict | None:
        key = artist_key(name)
        if key in self._deezer:
            return self._deezer.get(key)
        try:
            data = self._fetch(f"{DEEZER}/search/artist?" + urllib.parse.urlencode({"q": name, "limit": 5}))
        except urllib.error.URLError, TimeoutError, json.JSONDecodeError:
            return None  # rien en cache : on réessaiera la prochaine fois
        found = None
        for artist in data.get("data") or []:
            if artist_key(artist.get("name", "")) == key:
                found = {
                    "id": artist["id"],
                    "link": artist.get("link"),
                    "picture": artist.get("picture_medium"),
                    "fans": artist.get("nb_fan"),
                }
                break
        self._deezer.set(key, found)
        return found

    def search_tracks(self, query: str) -> list[dict]:
        """Titres correspondant à une recherche libre (« artiste titre »), pour la liste des refus."""
        try:
            data = self._fetch(f"{DEEZER}/search/track?" + urllib.parse.urlencode({"q": query, "limit": 15}))
        except urllib.error.URLError, TimeoutError, json.JSONDecodeError:
            return []
        # Un même titre revient pour chaque édition (album, compilation) : on ne le garde qu'une fois.
        found = {}
        for track in data.get("data") or []:
            artist, title = (track.get("artist") or {}).get("name"), track.get("title")
            if artist and title:
                found.setdefault((artist_key(artist), title.casefold()), {"artist": artist, "title": title})
        return list(found.values())[:6]

    def track_info(self, artist: str, title: str) -> dict:
        """Pochette, lien et extrait d'un titre précis (mode titres). Champs à None si introuvable."""
        track = self.deezer_track(artist, title)
        return {
            "cover": track and track["cover"],
            "album": track and track["album"],
            "deezer": track and track["link"],
            "preview": self.track_preview(track["id"]) if track else None,
        }

    def deezer_track(self, artist: str, title: str) -> dict | None:
        key = track_key(track_label(artist, title))
        if key in self._deezer_tracks:
            return self._deezer_tracks.get(key)
        query = f"artist:{_lucene_phrase(artist)} track:{_lucene_phrase(title)}"
        try:
            data = self._fetch(f"{DEEZER}/search/track?" + urllib.parse.urlencode({"q": query, "limit": 5}))
        except urllib.error.URLError, TimeoutError, json.JSONDecodeError:
            return None
        found = None
        for track in data.get("data") or []:
            same_artist = artist_key((track.get("artist") or {}).get("name", "")) == artist_key(artist)
            if same_artist and title_key(track.get("title", "")) == title_key(title):
                album = track.get("album") or {}
                found = {
                    "id": track["id"],
                    "link": track.get("link"),
                    "cover": album.get("cover_medium"),
                    "album": album.get("title"),
                }
                break
        self._deezer_tracks.set(key, found)
        return found

    def track_preview(self, track_id: int) -> str | None:
        """Lien de l'extrait d'un titre : signé et périssable, redemandé après PREVIEW_TTL."""
        cached = self._track_previews.get(track_id)
        if cached and time.monotonic() - cached[0] < PREVIEW_TTL:
            return cached[1]
        try:
            data = self._fetch(f"{DEEZER}/track/{track_id}")
        except urllib.error.URLError, TimeoutError, json.JSONDecodeError:
            return None
        url = data.get("preview") or None
        self._track_previews[track_id] = (time.monotonic(), url)
        return url

    def preview(self, deezer_id: int) -> dict | None:
        """Extrait de 30 s du titre le plus écouté ; le lien expire, donc gardé en mémoire peu de temps."""
        cached = self._previews.get(deezer_id)
        if cached and time.monotonic() - cached[0] < PREVIEW_TTL:
            return cached[1]
        try:
            data = self._fetch(f"{DEEZER}/artist/{deezer_id}/top?limit=1")
        except urllib.error.URLError, TimeoutError, json.JSONDecodeError:
            return None
        tracks = data.get("data") or []
        result = None
        if tracks and tracks[0].get("preview"):
            track = tracks[0]
            result = {"title": track.get("title"), "url": track["preview"], "link": track.get("link")}
        self._previews[deezer_id] = (time.monotonic(), result)
        return result

    def musicbrainz_artist(self, name: str) -> dict | None:
        key = artist_key(name)
        if key in self._musicbrainz:
            return self._musicbrainz.get(key)
        query = urllib.parse.urlencode({"query": f"artist:{_lucene_phrase(name)}", "fmt": "json", "limit": 3})
        data = self._musicbrainz_get(f"{MUSICBRAINZ}/artist/?{query}")
        if data is None:
            return None
        found = None
        for artist in data.get("artists") or []:
            if artist.get("score", 0) >= 90 and artist_key(artist.get("name", "")) == key:
                tags = sorted((t for t in artist.get("tags") or [] if t.get("count", 0) > 0), key=lambda t: -t["count"])
                found = {
                    "id": artist["id"],
                    "country": artist.get("country"),
                    "genres": [t["name"] for t in tags[:MAX_GENRES]],
                }
                break
        self._musicbrainz.set(key, found)
        return found

    def _musicbrainz_get(self, url: str) -> dict | None:
        """Appel MusicBrainz espacé d'au moins MB_INTERVAL, réessayé quand le serveur est saturé."""
        for attempt in range(MB_RETRIES):
            with self._mb_lock:
                wait = self._mb_last + MB_INTERVAL * (attempt + 1) - time.monotonic()
                if wait > 0:
                    time.sleep(wait)
                self._mb_last = time.monotonic()
                try:
                    data = self._fetch(url)
                except urllib.error.HTTPError as error:
                    if error.code in (429, 503):
                        continue
                    return None
                except urllib.error.URLError, TimeoutError, json.JSONDecodeError:
                    return None
            if "error" not in data:  # « server is currently busy », renvoyé avec un code 200 parfois
                return data
        return None
