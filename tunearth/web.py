"""Interface web locale : API JSON pour la page Vue (dossier web/), servie sur 127.0.0.1."""

import json
import os
import tempfile
import threading
from collections import Counter
from pathlib import Path

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.middleware import Middleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse, RedirectResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from .info import ArtistInfo
from .normalize import TRACK_SEP, artist_key, track_label
from .profile import Dislikes, combine
from .recommend import (
    Library,
    LibraryError,
    MissingMatrixError,
    Recommendation,
    build_negative,
    build_profile,
    known_cols,
    limit_per_artist,
    load_library,
    recommend_als,
    recommend_cosine,
)
from .spotify import SpotifyExportError, load_spotify
from .spotify_api import SpotifyAccount, SpotifyError

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "web" / "dist"
MAX_UPLOAD = 200 * 1024 * 1024  # l'historique étendu de Spotify peut peser plusieurs dizaines de Mo
MAX_RESULTS = 100
SHRINK = 10.0
ALS = {"factors": 64, "iterations": 15, "alpha": 20.0}
# Mode titres : un titre doit avoir au moins ce nombre d'auditeurs (en dessous, la similarité n'est que du bruit).
TRACK_MIN_LISTENERS = 3
TRACK_TOP = 500  # titres de ton profil pris en compte
TRACKS_PER_ARTIST = 2  # pour une liste variée
# Profil enregistré par l'interface (goûts, titres aimés, refus, réglages) : rien d'autre n'est gardé.
PROFILE_KEYS = ("tastes", "tracks", "dislikes", "settings")
MAX_PROFILE = 5 * 1024 * 1024
# Une page web ouverte ailleurs ne doit pas pouvoir lire ton profil en se faisant passer pour 127.0.0.1
# (« DNS rebinding ») : seules ces adresses sont acceptées. « testserver » est celle des tests.
ALLOWED_HOSTS = ["127.0.0.1", "localhost", "testserver"]
MAX_PLAYLIST = 100


def _error(message: str, status: int = 400) -> JSONResponse:
    return JSONResponse({"error": message}, status_code=status)


def _track_result(rec: Recommendation) -> dict:
    """Recommandation de titre pour l'interface : artiste et titre séparés, raisons en « titre · artiste »."""
    artist, _, title = rec.name.partition(TRACK_SEP)
    because = []
    for label in rec.because:
        b_artist, _, b_title = label.partition(TRACK_SEP)
        because.append({"artist": b_artist, "title": b_title})
    return {"name": artist, "title": title, "score": rec.score, "listeners": rec.listeners, "because": because}


def create_app(
    data_dir: Path,
    min_listeners: int = 10,
    min_user_artists: int = 3,
    library: Library | None = None,
    info: ArtistInfo | None = None,
    dist: Path | None = DIST,
    track_library: Library | None = None,
    port: int = 8765,
    spotify: SpotifyAccount | None = None,
) -> Starlette:
    """Application web. Les matrices et `info` peuvent être fournis (tests) ; sinon chargés à la demande."""
    state = {"artists": library, "tracks": track_library}
    lock = threading.Lock()
    info = info or ArtistInfo(data_dir / "cache")
    # Spotify n'accepte en http que l'adresse 127.0.0.1 (pas « localhost ») comme retour de connexion.
    spotify = spotify or SpotifyAccount(data_dir / "spotify.json", f"http://127.0.0.1:{port}/callback")

    def get_library(kind: str = "artists") -> Library:
        with lock:
            if state[kind] is None:
                floor = min_listeners if kind == "artists" else min(min_listeners, TRACK_MIN_LISTENERS)
                state[kind] = load_library(data_dir, floor, min_user_artists, kind)
            return state[kind]

    def tracks_ready() -> bool:
        return state["tracks"] is not None or (data_dir / "tracks" / "matrix.npz").exists()

    def status(request: Request):
        try:
            lib = get_library()
        except LibraryError as error:
            return JSONResponse({"ready": False, "message": str(error)})
        days = len(list((data_dir / "parts").glob("*.npz"))) if (data_dir / "parts").is_dir() else None
        return JSONResponse(
            {
                "ready": True,
                "users": lib.matrix.shape[0],
                "artists": lib.matrix.shape[1],
                "days": days,
                "tracks": tracks_ready(),
            }
        )

    def search_artists(request: Request):
        query = artist_key(request.query_params.get("q", ""))
        if len(query) < 2:
            return JSONResponse([])
        lib = get_library()
        matches = [(key, col) for key, col in lib.key_to_col.items() if query in key]
        # Le début du nom d'abord, puis les plus écoutés.
        matches.sort(key=lambda m: (not m[0].startswith(query), -int(lib.listeners[m[1]])))
        return JSONResponse([{"name": lib.names[col], "listeners": int(lib.listeners[col])} for _, col in matches[:10]])

    async def import_spotify(request: Request):
        body = await request.body()
        if not body:
            return _error("Fichier vide.")
        if len(body) > MAX_UPLOAD:
            return _error("Fichier trop lourd (200 Mo maximum).", 413)

        def parse():
            suffix = ".zip" if body[:2] == b"PK" else ".json"
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / f"export{suffix}"
                path.write_bytes(body)
                export = load_spotify(path)
            lib = get_library()
            tastes = [
                {"name": name, "weight": round(weight, 3), "known": lib.col(name) is not None}
                for name, weight in export.weights.most_common()
            ]
            dislikes = {
                "artists": sorted(export.dislikes.artists),
                "tracks": [{"artist": a, "title": t} for a, t in dict.fromkeys(export.dislikes.tracks)],
            }
            track_lib = get_library("tracks") if tracks_ready() else None
            tracks = []
            for label, weight in export.tracks.most_common():
                artist, _, title = label.partition(TRACK_SEP)
                known = track_lib.col(label) is not None if track_lib else None
                tracks.append({"artist": artist, "title": title, "weight": round(weight, 3), "known": known})
            return {"tastes": tastes, "dislikes": dislikes, "tracks": tracks}

        try:
            return JSONResponse(await run_in_threadpool(parse))
        except SpotifyExportError as error:
            return _error(str(error))

    async def recommend(request: Request):
        try:
            payload = await request.json()
        except ValueError:
            return _error("Requête invalide.")
        if payload.get("mode") == "tracks":
            return await recommend_tracks(payload)
        try:
            weights: Counter = Counter()
            for taste in payload.get("tastes") or []:
                weights[str(taste["name"])] += float(taste.get("weight", 1.0))
            n = max(1, min(int(payload.get("n", 30)), MAX_RESULTS))
            top = max(1, int(payload.get("top", 50)))
            discovery = min(max(float(payload.get("discovery", 0.0)), 0.0), 1.5)
            method = payload.get("method", "cosine")
            avoid = min(max(float(payload.get("avoid", 0.5)), 0.0), 2.0)
            raw = payload.get("dislikes") or {}
            dislikes = Dislikes(
                {str(name) for name in [*(raw.get("artists") or []), *(payload.get("exclude") or [])]},
                [(str(t["artist"]), str(t["title"])) for t in raw.get("tracks") or []],
            )
        except ValueError, TypeError, KeyError, AttributeError:
            return _error("Requête invalide.")
        if method not in ("cosine", "als"):
            return _error("Méthode inconnue.")
        if not weights:
            return _error("Ajoute au moins un artiste.")

        positives, negatives = combine(weights, dislikes)
        if not positives:
            return _error("Tous tes artistes sont dans tes refus : ajoute au moins un artiste que tu aimes.")

        def compute():
            lib = get_library()
            cols, profile, missing = build_profile(lib, positives, top)
            options = {
                "discovery": discovery,
                "exclude": known_cols(lib, positives),
                "negative": build_negative(lib, negatives),
                "avoid": avoid,
            }
            if method == "als":
                results = recommend_als(lib, cols, profile, n, None, **options, **ALS)
            else:
                results = recommend_cosine(lib, cols, profile, n, SHRINK, None, **options)
            return cols, results, missing

        # Calcul lourd (l'ALS s'entraîne à la première demande) : hors de la boucle d'événements.
        cols, results, missing = await run_in_threadpool(compute)
        return JSONResponse(
            {
                "results": [
                    {"name": r.name, "score": r.score, "listeners": r.listeners, "because": r.because} for r in results
                ],
                "profile": len(cols),
                "missing": missing,
            }
        )

    async def recommend_tracks(payload: dict):
        """Titres écoutés par les mêmes gens que tes titres likés ; par défaut, d'artistes que tu ne connais pas."""
        try:
            weights: Counter = Counter()
            for track in payload.get("tracks") or []:
                weights[track_label(str(track["artist"]), str(track["title"]))] += float(track.get("weight", 1.0))
            n = max(1, min(int(payload.get("n", 30)), MAX_RESULTS))
            top = max(1, int(payload.get("top", TRACK_TOP)))
            discovery = min(max(float(payload.get("discovery", 0.0)), 0.0), 1.5)
            method = payload.get("method", "cosine")
            avoid = min(max(float(payload.get("avoid", 0.5)), 0.0), 2.0)
            fresh = bool(payload.get("fresh", True))
            raw = payload.get("dislikes") or {}
            disliked_artists = [str(name) for name in raw.get("artists") or []]
            disliked_tracks = [track_label(str(t["artist"]), str(t["title"])) for t in raw.get("tracks") or []]
            known_artists = [str(t["name"]) for t in payload.get("tastes") or []]
        except ValueError, TypeError, KeyError, AttributeError:
            return _error("Requête invalide.")
        if method not in ("cosine", "als"):
            return _error("Méthode inconnue.")
        if not weights:
            return _error("Ajoute au moins un titre que tu aimes (dépose ton export Spotify).")

        def compute():
            lib = get_library("tracks")
            cols, profile, missing = build_profile(lib, weights, top)
            skipped = [*disliked_artists]
            if fresh:  # artistes déjà dans tes goûts ou tes titres likés
                skipped += known_artists + [label.partition(TRACK_SEP)[0] for label in weights]
            options = {
                "discovery": discovery,
                "exclude": [*known_cols(lib, weights), *lib.cols_by_artists(skipped)],
                "negative": build_negative(lib, dict.fromkeys(disliked_tracks, 1.0)),
                "avoid": avoid,
            }
            # De quoi choisir après la limite par artiste.
            pool = n * 4
            if method == "als":
                results = recommend_als(lib, cols, profile, pool, None, **options, **ALS)
            else:
                results = recommend_cosine(lib, cols, profile, pool, SHRINK, None, **options)
            return cols, limit_per_artist(results, TRACKS_PER_ARTIST, n), missing

        cols, results, missing = await run_in_threadpool(compute)
        return JSONResponse({"results": [_track_result(r) for r in results], "profile": len(cols), "missing": missing})

    profile_path = data_dir / "profile.json"
    profile_lock = threading.Lock()

    async def profile(request: Request):
        """Ton profil, gardé dans data/profile.json : le même quel que soit le navigateur."""
        if request.method == "GET":
            try:
                return JSONResponse(json.loads(profile_path.read_text(encoding="utf-8")))
            except OSError, ValueError:
                return JSONResponse({})
        # Exiger du JSON force le navigateur à demander la permission (CORS) avant tout envoi depuis un autre
        # site : permission que le serveur ne donne jamais.
        if request.headers.get("content-type", "").split(";")[0].strip() != "application/json":
            return _error("Profil attendu en JSON.", 415)
        body = await request.body()
        if len(body) > MAX_PROFILE:
            return _error("Profil trop lourd.", 413)
        try:
            payload = json.loads(body)
        except ValueError:
            return _error("Profil illisible.")
        if not isinstance(payload, dict):
            return _error("Profil illisible.")
        kept = {key: payload[key] for key in PROFILE_KEYS if key in payload}

        def write():
            with profile_lock:
                profile_path.parent.mkdir(parents=True, exist_ok=True)
                tmp = profile_path.with_suffix(".tmp")
                tmp.write_text(json.dumps(kept, ensure_ascii=False), encoding="utf-8")
                os.replace(tmp, profile_path)

        await run_in_threadpool(write)
        return JSONResponse({"saved": True})

    def _json_only(request: Request) -> JSONResponse | None:
        """Exiger du JSON : un autre site ne peut alors rien envoyer sans une permission (CORS) jamais donnée."""
        if request.headers.get("content-type", "").split(";")[0].strip() != "application/json":
            return _error("Requête attendue en JSON.", 415)
        return None

    async def spotify_account(request: Request):
        """État de la connexion Spotify ; PUT enregistre le Client ID, DELETE déconnecte."""
        if request.method == "GET":
            return JSONResponse(spotify.status())
        if request.method == "DELETE":
            spotify.disconnect()
            return JSONResponse(spotify.status())
        if refused := _json_only(request):
            return refused
        try:
            payload = await request.json()
            spotify.set_client_id(str(payload["client_id"]))
        except ValueError, TypeError, KeyError:
            return _error("Client ID manquant.")
        except SpotifyError as error:
            return _error(str(error))
        return JSONResponse(spotify.status())

    def spotify_login(request: Request):
        try:
            return RedirectResponse(spotify.login_url())
        except SpotifyError as error:
            return _error(str(error))

    async def spotify_callback(request: Request):
        """Retour de Spotify après « Accepter » : on échange le code contre des jetons, puis retour à la page."""
        params = request.query_params
        if params.get("error"):
            return RedirectResponse("/?spotify=refused")
        try:
            await run_in_threadpool(spotify.finish_login, params.get("code", ""), params.get("state", ""))
        except SpotifyError:
            return RedirectResponse("/?spotify=failed")
        return RedirectResponse("/?spotify=connected")

    async def spotify_playlist(request: Request):
        if refused := _json_only(request):
            return refused
        try:
            payload = await request.json()
            name = str(payload.get("name") or "Tunearth").strip()[:100] or "Tunearth"
            tracks = [(str(t["artist"]), str(t["title"])) for t in payload["tracks"]][:MAX_PLAYLIST]
        except ValueError, TypeError, KeyError, AttributeError:
            return _error("Requête invalide.")
        if not tracks:
            return _error("Aucun titre à mettre dans la playlist.")
        description = "Recommandations Tunearth d'après mes titres likés."
        try:
            return JSONResponse(await run_in_threadpool(spotify.create_playlist, name, tracks, description))
        except SpotifyError as error:
            return _error(str(error), 502)

    async def spotify_like(request: Request):
        """Like Spotify d'un titre aimé dans Tunearth (si le compte est connecté avec cette permission)."""
        if refused := _json_only(request):
            return refused
        try:
            payload = await request.json()
            artist, title = str(payload["artist"]), str(payload["title"])
        except ValueError, TypeError, KeyError:
            return _error("Requête invalide.")
        if not spotify.status()["can_like"]:
            return JSONResponse({"liked": False, "reason": "not_allowed"})
        try:
            found = await run_in_threadpool(spotify.like_track, artist, title)
        except SpotifyError as error:
            return _error(str(error), 502)
        return JSONResponse({"liked": found, "reason": None if found else "not_found"})

    def spotify_devices(request: Request):
        if not spotify.status()["can_play"]:
            return JSONResponse([])
        try:
            return JSONResponse(spotify.devices())
        except SpotifyError as error:
            return _error(str(error), 502)

    async def spotify_play(request: Request):
        """Lance des titres sur un de tes appareils Spotify (application ouverte sur ton PC, téléphone…)."""
        if refused := _json_only(request):
            return refused
        try:
            payload = await request.json()
            tracks = [(str(t["artist"]), str(t["title"])) for t in payload["tracks"]]
            device_id = payload.get("device_id") or None
        except ValueError, TypeError, KeyError, AttributeError:
            return _error("Requête invalide.")
        if not tracks:
            return _error("Aucun titre à écouter.")
        try:
            return JSONResponse(await run_in_threadpool(spotify.play, tracks, device_id))
        except SpotifyError as error:
            return _error(str(error), 502)

    async def spotify_volume(request: Request):
        if refused := _json_only(request):
            return refused
        try:
            payload = await request.json()
            percent = int(payload["percent"])
            device_id = payload.get("device_id") or None
        except ValueError, TypeError, KeyError, AttributeError:
            return _error("Requête invalide.")
        try:
            await run_in_threadpool(spotify.set_volume, percent, device_id)
        except SpotifyError as error:
            return _error(str(error), 502)
        return JSONResponse({"volume": max(0, min(100, percent))})

    def artist_info(request: Request):
        name = request.query_params.get("name", "").strip()
        source = request.query_params.get("source")
        if not name:
            return _error("Nom manquant.")
        if source == "deezer":
            return JSONResponse(info.deezer_info(name))
        if source == "musicbrainz":
            return JSONResponse(info.musicbrainz_info(name))
        return _error("Source inconnue : deezer ou musicbrainz.")

    def track_info(request: Request):
        artist = request.query_params.get("artist", "").strip()
        title = request.query_params.get("title", "").strip()
        if not artist or not title:
            return _error("Artiste ou titre manquant.")
        return JSONResponse(info.track_info(artist, title))

    def search_tracks(request: Request):
        query = request.query_params.get("q", "").strip()
        if len(query) < 2:
            return JSONResponse([])
        lib = get_library()
        # Un refus ne compte que si l'artiste est dans la matrice : Deezer écrit parfois autrement (« KoЯn »).
        tracks = [{**track, "known": lib.col(track["artist"]) is not None} for track in info.search_tracks(query)]
        tracks.sort(key=lambda track: not track["known"])
        return JSONResponse(tracks)

    routes = [
        Route("/api/status", status),
        Route("/api/artists", search_artists),
        Route("/api/tracks", search_tracks),
        Route("/api/import/spotify", import_spotify, methods=["POST"]),
        Route("/api/recommend", recommend, methods=["POST"]),
        Route("/api/artist-info", artist_info),
        Route("/api/track-info", track_info),
        Route("/api/profile", profile, methods=["GET", "PUT"]),
        Route("/api/spotify", spotify_account, methods=["GET", "PUT", "DELETE"]),
        Route("/api/spotify/login", spotify_login),
        Route("/api/spotify/playlist", spotify_playlist, methods=["POST"]),
        Route("/api/spotify/like", spotify_like, methods=["POST"]),
        Route("/api/spotify/devices", spotify_devices),
        Route("/api/spotify/play", spotify_play, methods=["POST"]),
        Route("/api/spotify/volume", spotify_volume, methods=["POST"]),
        Route("/callback", spotify_callback),
    ]
    if dist and (dist / "index.html").exists():
        routes.append(Mount("/", StaticFiles(directory=dist, html=True)))
    else:
        routes.append(
            Route("/", lambda request: PlainTextResponse("Interface non compilée : lance « npm run build » dans web/."))
        )

    async def library_error(request: Request, error: LibraryError):
        return _error(str(error), 503 if isinstance(error, MissingMatrixError) else 400)

    return Starlette(
        routes=routes,
        exception_handlers={LibraryError: library_error},
        middleware=[Middleware(TrustedHostMiddleware, allowed_hosts=ALLOWED_HOSTS)],
    )
