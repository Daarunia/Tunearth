"""Ligne de commande : tunearth {download,build,recommend,serve} …"""

import argparse
import csv
import webbrowser
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _cmd_download(args) -> None:
    from .download import download_latest

    files = download_latest(args.days, args.data / "dumps")
    print(f"{len(files)} dump(s) disponible(s) dans {args.data / 'dumps'}")


def _cmd_build(args) -> None:
    from .build import ARTISTS, TRACKS, merge_parts, parse_dump

    dumps = sorted((args.data / "dumps").glob("*.tar.zst"))
    if not dumps:
        raise SystemExit("Aucun dump : lance d'abord « tunearth download ».")
    kinds = [ARTISTS] if args.no_tracks else [ARTISTS, TRACKS]
    for kind in kinds:
        parts = args.data / "parts" if kind == ARTISTS else args.data / "parts" / TRACKS
        for dump in dumps:
            parse_dump(dump, parts, kind)
        merge_parts(parts, args.data, kind)


def _load_tastes(args):
    """Poids des artistes aimés et refus, d'après l'export Spotify et les options."""
    from .profile import Dislikes
    from .spotify import SpotifyExportError, load_artist_list, load_spotify

    weights: Counter = Counter()
    dislikes = Dislikes(set(args.dislike or []))
    if args.spotify:
        try:
            export = load_spotify(args.spotify)
        except SpotifyExportError as error:
            raise SystemExit(str(error)) from error
        weights.update(export.weights)
        dislikes.update(export.dislikes)
    if args.artists:
        weights.update(load_artist_list(args.artists))
    for name in args.artist or []:
        weights[name] += 1.0
    if not weights:
        raise SystemExit("Indique tes goûts avec --spotify, --artists ou --artist.")
    return weights, dislikes


def _cmd_recommend(args) -> None:
    from .profile import combine
    from .recommend import (
        LibraryError,
        build_negative,
        build_profile,
        known_cols,
        load_library,
        recommend_als,
        recommend_cosine,
    )

    weights, dislikes = _load_tastes(args)
    positives, negatives = combine(weights, dislikes)
    try:
        library = load_library(args.data, args.min_listeners, args.min_user_artists)
        print(f"Matrice : {library.matrix.shape[0]:,} utilisateurs × {library.matrix.shape[1]:,} artistes")
        cols, profile, missing = build_profile(library, positives, args.top)
    except LibraryError as error:
        raise SystemExit(str(error)) from error
    negative = build_negative(library, negatives)
    print(f"Profil : {len(cols)} artistes reconnus sur {len(positives)}, {len(negative[0]) if negative else 0} refus")
    options = {
        "discovery": args.discovery,
        "exclude": known_cols(library, positives),
        "negative": negative,
        "avoid": args.avoid,
    }
    if missing and args.verbose:
        print("Introuvables :", ", ".join(missing[:50]))

    if args.method == "als":
        print(f"Entraînement ALS ({args.factors} dimensions, {args.iterations} itérations)…", flush=True)
        results = recommend_als(
            library,
            cols,
            profile,
            args.n,
            args.max_listeners,
            args.factors,
            args.iterations,
            args.alpha,
            **options,
        )
    else:
        results = recommend_cosine(library, cols, profile, args.n, args.shrink, args.max_listeners, **options)

    print()
    width = max((len(r.name) for r in results), default=10)
    for rank, r in enumerate(results, 1):
        print(f"{rank:3}. {r.name:<{width}}  {r.listeners:>6} auditeurs  ← {', '.join(r.because)}")

    if args.csv:
        with open(args.csv, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(["rang", "artiste", "score", "auditeurs", "parce_que"])
            for rank, r in enumerate(results, 1):
                writer.writerow([rank, r.name, f"{r.score:.5f}", r.listeners, " | ".join(r.because)])
        print(f"\nRésultats enregistrés dans {args.csv}")


def _cmd_serve(args) -> None:
    import uvicorn

    from .web import create_app

    app = create_app(args.data, args.min_listeners, args.min_user_artists, port=args.port)
    url = f"http://127.0.0.1:{args.port}"
    print(f"Tunearth : {url}  (Ctrl+C pour arrêter)")
    if not args.no_browser:
        webbrowser.open(url)
    # 127.0.0.1 seulement : l'interface n'est pas exposée sur le réseau local.
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")


def main() -> None:
    parser = argparse.ArgumentParser(prog="tunearth", description=__doc__)
    parser.add_argument("--data", type=Path, default=ROOT / "data", help="dossier des données (défaut : ./data)")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("download", help="télécharge les derniers dumps quotidiens de ListenBrainz")
    p.add_argument("--days", type=int, default=7, help="nombre de jours à récupérer (~250 Mo par jour)")
    p.set_defaults(func=_cmd_download)

    p = sub.add_parser("build", help="construit les matrices utilisateurs × artistes et utilisateurs × titres")
    p.add_argument("--no-tracks", action="store_true", help="artistes seulement (plus rapide, pas de mode titres)")
    p.set_defaults(func=_cmd_build)

    p = sub.add_parser("recommend", help="recommande des artistes à partir de tes goûts")
    p.add_argument("--spotify", type=Path, help="export Spotify : my_spotify_data.zip, son dossier ou un .json")
    p.add_argument("--artists", type=Path, help="fichier texte, un artiste par ligne (« Nom ; poids » possible)")
    p.add_argument("--artist", action="append", help="un artiste (option répétable)")
    p.add_argument("--dislike", action="append", help="un artiste à éviter, et ses voisins (option répétable)")
    p.add_argument("--avoid", type=float, default=0.5, help="force des refus : 0 = aucune, 1 = forte")
    p.add_argument("--method", choices=["cosine", "als"], default="cosine")
    p.add_argument("-n", type=int, default=30, help="nombre de recommandations")
    p.add_argument("--top", type=int, default=50, help="nombre de tes artistes pris en compte")
    p.add_argument("--min-listeners", type=int, default=10, help="auditeurs minimum pour garder un artiste")
    p.add_argument("--min-user-artists", type=int, default=3, help="artistes minimum pour garder un utilisateur")
    p.add_argument("--max-listeners", type=int, help="écarte les artistes plus populaires que ça (découverte)")
    p.add_argument(
        "--discovery", type=float, default=0.0, help="pénalise la popularité : 0 = aucune, 0.5 = nette, 1 = forte"
    )
    p.add_argument("--shrink", type=float, default=10.0, help="cosinus : atténuation si peu d'auditeurs communs")
    p.add_argument("--factors", type=int, default=64, help="ALS : dimensions latentes")
    p.add_argument("--iterations", type=int, default=15, help="ALS : itérations")
    p.add_argument("--alpha", type=float, default=20.0, help="ALS : poids de confiance des écoutes")
    p.add_argument("--csv", type=Path, help="enregistre aussi les résultats en CSV")
    p.add_argument("-v", "--verbose", action="store_true", help="affiche tes artistes introuvables")
    p.set_defaults(func=_cmd_recommend)

    p = sub.add_parser("serve", help="lance l'interface web locale")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--min-listeners", type=int, default=10, help="auditeurs minimum pour garder un artiste")
    p.add_argument("--min-user-artists", type=int, default=3, help="artistes minimum pour garder un utilisateur")
    p.add_argument("--no-browser", action="store_true", help="n'ouvre pas le navigateur")
    p.set_defaults(func=_cmd_serve)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
