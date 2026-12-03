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
from .normalize import artist_key
from .recommend import (
    Library,
    LibraryError,
    MissingMatrixError,
    build_profile,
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


def _error(message: str, status: int = 400) -> JSONResponse:
    return JSONResponse({"error": message}, status_code=status)


def create_app(
    data_dir: Path,
    min_listeners: int = 10,
    min_user_artists: int = 3,
    library: Library | None = None,
    info: ArtistInfo | None = None,
    dist: Path | None = DIST,
) -> Starlette:
    """Application web. `library` et `info` peuvent être fournis (tests) ; sinon chargés à la demande."""
    state = {"library": library}
    lock = threading.Lock()
    info = info or ArtistInfo(data_dir / "cache")

    def get_library() -> Library:
        with lock:
            if state["library"] is None:
                state["library"] = load_library(data_dir, min_listeners, min_user_artists)
            return state["library"]

    def status(request: Request):
        try:
            lib = get_library()
        except LibraryError as error:
            return JSONResponse({"ready": False, "message": str(error)})
        days = len(list((data_dir / "parts").glob("*.npz"))) if (data_dir / "parts").is_dir() else None
        return JSONResponse({"ready": True, "users": lib.matrix.shape[0], "artists": lib.matrix.shape[1], "days": days})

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
                weights = load_spotify(path)
            lib = get_library()
            return [
                {"name": name, "weight": round(weight, 3), "known": lib.col(name) is not None}
                for name, weight in weights.most_common()
            ]

        try:
            tastes = await run_in_threadpool(parse)
        except SpotifyExportError as error:
            return _error(str(error))
        return JSONResponse({"tastes": tastes})

    async def recommend(request: Request):
        try:
            payload = await request.json()
            weights: Counter = Counter()
            for taste in payload.get("tastes") or []:
                weights[str(taste["name"])] += float(taste.get("weight", 1.0))
            n = max(1, min(int(payload.get("n", 30)), MAX_RESULTS))
            top = max(1, int(payload.get("top", 50)))
            discovery = min(max(float(payload.get("discovery", 0.0)), 0.0), 1.5)
            method = payload.get("method", "cosine")
            excluded_names = [str(name) for name in payload.get("exclude") or []]
        except ValueError, TypeError, KeyError, AttributeError:
            return _error("Requête invalide.")
        if method not in ("cosine", "als"):
            return _error("Méthode inconnue.")
        if not weights:
            return _error("Ajoute au moins un artiste.")

        def compute():
            lib = get_library()
            cols, profile, missing = build_profile(lib, weights, top)
            exclude = [col for name in excluded_names if (col := lib.col(name)) is not None]
            if method == "als":
                results = recommend_als(lib, cols, profile, n, None, discovery=discovery, exclude=exclude, **ALS)
            else:
                results = recommend_cosine(lib, cols, profile, n, SHRINK, None, discovery=discovery, exclude=exclude)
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

    routes = [
        Route("/api/status", status),
        Route("/api/artists", search_artists),
        Route("/api/import/spotify", import_spotify, methods=["POST"]),
        Route("/api/recommend", recommend, methods=["POST"]),
        Route("/api/artist-info", artist_info),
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
