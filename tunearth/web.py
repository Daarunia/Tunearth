"""Interface web locale : API JSON pour la page Vue (dossier web/), servie sur 127.0.0.1."""

import tempfile
import threading
from collections import Counter
from pathlib import Path

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse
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
) -> Starlette:
    """Application web. Les matrices et `info` peuvent être fournis (tests) ; sinon chargés à la demande."""
    state = {"artists": library, "tracks": track_library}
    lock = threading.Lock()
    info = info or ArtistInfo(data_dir / "cache")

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
    ]
    if dist and (dist / "index.html").exists():
        routes.append(Mount("/", StaticFiles(directory=dist, html=True)))
    else:
        routes.append(
            Route("/", lambda request: PlainTextResponse("Interface non compilée : lance « npm run build » dans web/."))
        )

    async def library_error(request: Request, error: LibraryError):
        return _error(str(error), 503 if isinstance(error, MissingMatrixError) else 400)

    return Starlette(routes=routes, exception_handlers={LibraryError: library_error})
