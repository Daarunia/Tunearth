"""Connexion à ton compte Spotify (OAuth avec PKCE) : playlists, likes, et lecture sur tes appareils.

Il faut une app développeur Spotify à toi (gratuite, compte Premium exigé par Spotify depuis 2026), avec
l'adresse de retour http://127.0.0.1:8765/callback. Son Client ID et tes jetons sont gardés dans
data/spotify.json, sur ta machine. PKCE évite toute clé secrète : le Client ID seul ne donne aucun accès.
"""

import base64
import hashlib
import json
import os
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from pathlib import Path

from .info import JsonCache
from .normalize import artist_key, title_key, track_key, track_label

AUTHORIZE = "https://accounts.spotify.com/authorize"
TOKEN = "https://accounts.spotify.com/api/token"
API = "https://api.spotify.com/v1"
# Créer une playlist privée, liker un titre (l'ajouter à tes Titres likés), lancer la lecture sur un de tes
# appareils et voir lesquels sont ouverts : rien d'autre, ni lecture de ta bibliothèque ni de tes écoutes.
LIKE_SCOPE = "user-library-modify"
PLAY_SCOPES = ("user-modify-playback-state", "user-read-playback-state")
SCOPES = " ".join(["playlist-modify-private", LIKE_SCOPE, *PLAY_SCOPES])
MAX_PLAY = 100  # titres envoyés d'un coup à la lecture
PENDING_TTL = 10 * 60  # durée de validité d'une connexion commencée
SEARCH_PAUSE = 0.15  # secondes entre deux recherches : une playlist de 100 titres prend ~20 s
MAX_RETRY_AFTER = 30


class SpotifyError(RuntimeError):
    """Échec côté Spotify : message destiné à l'utilisateur."""


NO_DEVICE = "Aucun appareil Spotify ouvert : lance Spotify sur ton PC ou ton téléphone, puis réessaie."


def _http(method: str, url: str, data: bytes | None = None, headers: dict | None = None) -> dict:
    request = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    with urllib.request.urlopen(request, timeout=15) as response:
        body = response.read()
    return json.loads(body) if body else {}


def _challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _field(text: str) -> str:
    """Valeur pour un filtre de recherche Spotify (track:"…") : sans guillemets, qui le casseraient."""
    return text.replace('"', " ").strip()


class SpotifyAccount:
    def __init__(self, path: Path, redirect_uri: str, http: Callable = _http, sleep: Callable = time.sleep):
        self.path = path
        self.redirect_uri = redirect_uri
        self._http = http
        self._sleep = sleep
        self._lock = threading.Lock()
        self._pending: dict[str, tuple[float, str]] = {}  # state → (début, code_verifier)
        # URI Spotify déjà trouvées (clé du titre → URI) : relancer une liste ne refait pas les recherches.
        self._uris = JsonCache(path.with_name("spotify_tracks.json"))

    # --- Configuration et jetons, dans data/spotify.json ---
    def _load(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except OSError, ValueError:
            return {}

    def _save(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        os.replace(tmp, self.path)

    @property
    def client_id(self) -> str | None:
        return self._load().get("client_id") or None

    def set_client_id(self, client_id: str) -> None:
        client_id = client_id.strip()
        if not (len(client_id) == 32 and all(c in "0123456789abcdef" for c in client_id.lower())):
            raise SpotifyError("Client ID invalide : 32 caractères, à copier depuis ton app sur developer.spotify.com.")
        with self._lock:
            data = self._load()
            if data.get("client_id") != client_id:
                data = {"client_id": client_id}  # autre app : les anciens jetons ne valent plus rien
            self._save(data)

    def status(self) -> dict:
        data = self._load()
        connected = bool(data.get("refresh_token"))
        granted = set((data.get("scope") or "").split())
        return {
            "configured": bool(data.get("client_id")),
            "connected": connected,
            # Une connexion plus ancienne n'a pas ces permissions : il faut se reconnecter une fois.
            "can_like": connected and LIKE_SCOPE in granted,
            "can_play": connected and granted.issuperset(PLAY_SCOPES),
        }

    def disconnect(self) -> None:
        with self._lock:
            data = self._load()
            self._save({"client_id": data["client_id"]} if data.get("client_id") else {})

    # --- Connexion (Authorization Code + PKCE) ---
    def login_url(self) -> str:
        client_id = self.client_id
        if not client_id:
            raise SpotifyError("Indique d'abord le Client ID de ton app Spotify.")
        verifier = secrets.token_urlsafe(64)
        state = secrets.token_urlsafe(16)
        now = time.monotonic()
        with self._lock:
            self._pending = {s: p for s, p in self._pending.items() if now - p[0] < PENDING_TTL}
            self._pending[state] = (now, verifier)
        params = {
            "client_id": client_id,
            "response_type": "code",
            "redirect_uri": self.redirect_uri,
            "code_challenge_method": "S256",
            "code_challenge": _challenge(verifier),
            "scope": SCOPES,
            "state": state,
        }
        return f"{AUTHORIZE}?{urllib.parse.urlencode(params)}"

    def finish_login(self, code: str, state: str) -> None:
        with self._lock:
            pending = self._pending.pop(state, None)
        # Le state prouve que la connexion a été lancée depuis Tunearth, pas depuis un autre site.
        if pending is None or time.monotonic() - pending[0] > PENDING_TTL:
            raise SpotifyError("Connexion expirée ou inconnue : recommence depuis Tunearth.")
        self._token(
            {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": self.redirect_uri,
                "code_verifier": pending[1],
            }
        )

    def _token(self, form: dict) -> str:
        data = self._load()
        if not data.get("client_id"):
            raise SpotifyError("Indique d'abord le Client ID de ton app Spotify.")
        body = urllib.parse.urlencode({**form, "client_id": data["client_id"]}).encode()
        try:
            token = self._http("POST", TOKEN, body, {"Content-Type": "application/x-www-form-urlencoded"})
        except urllib.error.HTTPError as error:
            if form["grant_type"] == "refresh_token":
                self.disconnect()  # jeton révoqué : il faudra se reconnecter
            raise SpotifyError(f"Spotify refuse la connexion ({error.code}) : reconnecte-toi.") from error
        except urllib.error.URLError, TimeoutError, ValueError:
            raise SpotifyError("Spotify injoignable : vérifie ta connexion.") from None
        with self._lock:
            data = self._load()
            data["access_token"] = token["access_token"]
            data["expires_at"] = time.time() + int(token.get("expires_in", 3600)) - 60
            if token.get("refresh_token"):  # Spotify peut en donner un nouveau à chaque renouvellement
                data["refresh_token"] = token["refresh_token"]
            if token.get("scope") is not None:  # permissions accordées
                data["scope"] = token["scope"]
            self._save(data)
        return token["access_token"]

    def _access_token(self) -> str:
        data = self._load()
        if not data.get("refresh_token"):
            raise SpotifyError("Connecte-toi d'abord à Spotify.")
        if data.get("access_token") and data.get("expires_at", 0) > time.time():
            return data["access_token"]
        return self._token({"grant_type": "refresh_token", "refresh_token": data["refresh_token"]})

    # --- API ---
    def _api(self, method: str, path: str, payload: dict | None = None) -> dict:
        for _ in range(3):
            headers = {"Authorization": f"Bearer {self._access_token()}"}
            data = None
            if payload is not None:
                headers["Content-Type"] = "application/json"
                data = json.dumps(payload).encode()
            try:
                return self._http(method, f"{API}{path}", data, headers)
            except urllib.error.HTTPError as error:
                if error.code == 429:  # limite de débit : Spotify dit combien de temps attendre
                    wait = int(error.headers.get("Retry-After", "5") or 5) if error.headers else 5
                    if wait > MAX_RETRY_AFTER:
                        raise SpotifyError("Spotify limite les requêtes : réessaie dans quelques minutes.") from error
                    self._sleep(wait)
                    continue
                if error.code == 401:  # jeton expiré plus tôt que prévu
                    with self._lock:
                        stale = self._load()
                        stale.pop("access_token", None)
                        self._save(stale)
                    continue
                if error.code == 404 and path.startswith("/me/player"):
                    raise SpotifyError(NO_DEVICE) from error
                if error.code == 403:
                    raise SpotifyError(
                        "Spotify refuse l'accès (403) : ton compte doit être Premium et ajouté aux utilisateurs "
                        "de ton app (developer.spotify.com → ton app → User Management)."
                    ) from error
                raise SpotifyError(f"Erreur Spotify ({error.code}).") from error
            except urllib.error.URLError, TimeoutError, ValueError:
                raise SpotifyError("Spotify injoignable : vérifie ta connexion.") from None
        raise SpotifyError("Spotify ne répond pas correctement : réessaie plus tard.")

    def find_track(self, artist: str, title: str) -> str | None:
        """URI Spotify du titre : même artiste et même titre (éditions comprises), sinon None."""
        key = track_key(track_label(artist, title))
        if cached := self._uris.get(key):
            return cached
        uri = self._search_track(artist, title)
        if uri:  # un titre introuvable aujourd'hui peut arriver sur Spotify plus tard : pas gardé
            self._uris.set(key, uri)
        return uri

    def _search_track(self, artist: str, title: str) -> str | None:
        queries = [f'track:"{_field(title)}" artist:"{_field(artist)}"', f"{artist} {title}"]
        for query in queries:
            self._sleep(SEARCH_PAUSE)
            params = urllib.parse.urlencode({"q": query, "type": "track", "limit": 5})
            items = (self._api("GET", f"/search?{params}").get("tracks") or {}).get("items") or []
            for item in items:
                artists = {artist_key(a.get("name", "")) for a in item.get("artists") or []}
                if artist_key(artist) in artists and title_key(item.get("name", "")) == title_key(title):
                    return item.get("uri")
        return None

    def like_track(self, artist: str, title: str) -> bool:
        """Ajoute le titre à tes Titres likés Spotify ; False s'il est introuvable sur Spotify."""
        if not self.status()["can_like"]:
            raise SpotifyError("Reconnecte Spotify pour autoriser le like.")
        uri = self.find_track(artist, title)
        if not uri:
            return False
        # Remplace PUT /me/tracks depuis 2026 : les URI passent dans l'adresse.
        self._api("PUT", f"/me/library?{urllib.parse.urlencode({'uris': uri})}")
        return True

    def devices(self) -> list[dict]:
        """Tes appareils Spotify ouverts (PC, téléphone, enceinte…), l'actif en premier."""
        devices = self._api("GET", "/me/player/devices").get("devices") or []
        usable = [d for d in devices if d.get("id") and not d.get("is_restricted")]
        usable.sort(key=lambda d: not d.get("is_active"))
        return [
            {
                "id": d["id"],
                "name": d.get("name"),
                "type": d.get("type"),
                "active": bool(d.get("is_active")),
                # Volume actuel, et s'il peut être changé à distance (pas sur tous les téléphones).
                "volume": d.get("volume_percent"),
                "supports_volume": d.get("supports_volume", True),
            }
            for d in usable
        ]

    def play(self, tracks: list[tuple[str, str]], device_id: str | None = None) -> dict:
        """Lance ces titres à la suite sur un appareil (l'actif, sinon le premier ouvert)."""
        if not self.status()["can_play"]:
            raise SpotifyError("Reconnecte Spotify pour autoriser la lecture.")
        if not device_id:
            devices = self.devices()
            if not devices:
                raise SpotifyError(NO_DEVICE)
            device_id = devices[0]["id"]
        uris, missing = [], []
        for artist, title in tracks[:MAX_PLAY]:
            uri = self.find_track(artist, title)
            if uri:
                uris.append(uri)
            else:
                missing.append({"artist": artist, "title": title})
        if not uris:
            raise SpotifyError("Aucun de ces titres n'a été trouvé sur Spotify.")
        self._api("PUT", f"/me/player/play?{urllib.parse.urlencode({'device_id': device_id})}", {"uris": uris})
        return {"played": len(uris), "missing": missing}

    def set_volume(self, percent: int, device_id: str | None = None) -> None:
        """Volume de l'appareil (0 à 100) ; certains appareils (téléphones surtout) ne le permettent pas."""
        if not self.status()["can_play"]:
            raise SpotifyError("Reconnecte Spotify pour autoriser la lecture.")
        params = {"volume_percent": max(0, min(100, int(percent)))}
        if device_id:
            params["device_id"] = device_id
        self._api("PUT", f"/me/player/volume?{urllib.parse.urlencode(params)}")

    def create_playlist(self, name: str, tracks: list[tuple[str, str]], description: str = "") -> dict:
        """Playlist privée avec les titres trouvés sur Spotify ; renvoie son lien et les titres introuvables."""
        uris, missing = [], []
        for artist, title in tracks:
            uri = self.find_track(artist, title)
            if uri:
                uris.append(uri)
            else:
                missing.append({"artist": artist, "title": title})
        if not uris:
            raise SpotifyError("Aucun de ces titres n'a été trouvé sur Spotify.")
        playlist = self._api("POST", "/me/playlists", {"name": name, "public": False, "description": description})
        for start in range(0, len(uris), 100):  # 100 titres au plus par ajout
            self._api("POST", f"/playlists/{playlist['id']}/items", {"uris": uris[start : start + 100]})
        return {"url": (playlist.get("external_urls") or {}).get("spotify"), "added": len(uris), "missing": missing}
