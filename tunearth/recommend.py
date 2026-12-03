"""Recommandations d'artistes ou de titres : similarité cosinus, ou factorisation ALS (lib `implicit`).

Le même calcul sert aux deux matrices : seules les colonnes changent (artistes, ou titres « artiste␟titre »).
"""

import json
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import scipy.sparse as sp

from .normalize import TRACK_SEP, artist_key, track_key

# Colonnes de ton profil traitées d'un coup : la similarité est une matrice dense (colonnes × profil).
CHUNK = 64


class LibraryError(RuntimeError):
    """Matrice absente ou profil vide : message destiné à l'utilisateur."""


class MissingMatrixError(LibraryError):
    """La matrice n'a pas encore été construite (download puis build)."""


@dataclass
class Library:
    """Matrice utilisateurs × artistes filtrée, pondérée en log(1 + écoutes)."""

    matrix: sp.csr_matrix
    names: list[str]
    key_to_col: dict[str, int]
    listeners: np.ndarray  # nombre d'utilisateurs ayant écouté chaque artiste
    key: Callable[[str], str] = artist_key  # clé de comparaison d'un nom de colonne
    # Calculs réutilisés d'une recommandation à l'autre (serveur web) : voir _cosine_parts et fit_als.
    _cosine: tuple[sp.csr_matrix, sp.csr_matrix] | None = field(default=None, repr=False)
    _als: dict[tuple, object] = field(default_factory=dict, repr=False)
    _artists: np.ndarray | None = field(default=None, repr=False)

    def col(self, name: str) -> int | None:
        return self.key_to_col.get(self.key(name))

    def cols_by_artists(self, names: Iterable[str]) -> list[int]:
        """Matrice des titres : colonnes des titres de ces artistes."""
        if self._artists is None:
            self._artists = np.array([artist_key(name.partition(TRACK_SEP)[0]) for name in self.names])
        keys = list({artist_key(name) for name in names})
        return np.flatnonzero(np.isin(self._artists, keys)).tolist() if keys else []


@dataclass
class Recommendation:
    name: str
    score: float
    listeners: int
    because: list[str] = field(default_factory=list)


def load_library(data_dir: Path, min_listeners: int, min_user_artists: int, kind: str = "artists") -> Library:
    """Charge une matrice (« artists » ou « tracks ») ; écarte les colonnes trop confidentielles et les
    utilisateurs trop peu variés."""
    folder = data_dir if kind == "artists" else data_dir / kind
    matrix_path = folder / "matrix.npz"
    if not matrix_path.exists():
        if kind == "artists":
            raise MissingMatrixError("Pas de matrice : lance d'abord « tunearth download » puis « build ».")
        raise MissingMatrixError("Pas de matrice des titres : relance « tunearth build » (sans --no-tracks).")
    matrix = sp.load_npz(matrix_path).tocsr().astype(np.float32)
    meta = json.loads((folder / f"{kind}.json").read_text(encoding="utf-8"))
    key = artist_key if kind == "artists" else track_key
    return library_from_counts(matrix, meta["keys"], meta["names"], min_listeners, min_user_artists, key)


def library_from_counts(
    matrix: sp.csr_matrix,
    keys: list[str],
    names: list[str],
    min_listeners: int,
    min_user_artists: int,
    key: Callable[[str], str] = artist_key,
) -> Library:
    """Construit la bibliothèque à partir des écoutes brutes (utilisateurs × artistes)."""
    matrix = matrix.tocsr().astype(np.float32, copy=True)
    # Un gros importeur Last.fm peut avoir 10 000 écoutes d'un artiste : le log aplatit ces écarts.
    matrix.data = np.log1p(matrix.data)
    listeners = np.bincount(matrix.indices, minlength=matrix.shape[1])
    kept = np.flatnonzero(listeners >= min_listeners)
    matrix = matrix[:, kept]
    matrix = matrix[np.diff(matrix.indptr) >= min_user_artists]
    matrix.eliminate_zeros()

    kept_names = [names[i] for i in kept]
    key_to_col = {keys[i]: col for col, i in enumerate(kept)}
    listeners = np.bincount(matrix.indices, minlength=matrix.shape[1])
    return Library(matrix, kept_names, key_to_col, listeners, key)


def build_profile(library: Library, weights: Mapping[str, float], top: int) -> tuple[list[int], np.ndarray, list[str]]:
    """Colonnes et poids de tes `top` artistes présents dans la matrice, et les artistes introuvables."""
    found: dict[int, float] = {}
    missing = []
    for name, weight in sorted(weights.items(), key=lambda item: item[1], reverse=True):
        if weight <= 0:
            continue
        col = library.col(name)
        if col is None:
            missing.append(name)
        elif col in found or len(found) < top:
            found[col] = found.get(col, 0.0) + weight
    if not found:
        raise LibraryError("Aucun de tes artistes n'est dans la matrice : ajoute des dumps ou baisse --min-listeners.")
    cols = list(found)
    w = np.array([found[c] for c in cols], dtype=np.float64)
    return cols, w / w.sum(), missing


def known_cols(library: Library, names: Iterable[str]) -> list[int]:
    """Colonnes de tous tes artistes présents dans la matrice, au-delà des `top` du profil : à ne pas proposer."""
    return [col for name in names if (col := library.col(name)) is not None]


Negative = tuple[list[int], np.ndarray]
"""Profil négatif : colonnes des artistes rejetés et force de chaque refus (1 = artiste entier)."""


def build_negative(library: Library, negatives: Mapping[str, float]) -> Negative | None:
    """Colonnes et forces des refus présents dans la matrice (None s'il n'y en a aucun)."""
    found: dict[int, float] = {}
    for name, strength in negatives.items():
        col = library.col(name)
        if col is not None and strength > 0:
            found[col] = max(found.get(col, 0.0), min(strength, 1.0))
    if not found:
        return None
    cols = list(found)
    return cols, np.array([found[c] for c in cols], dtype=np.float64)


def _avoid_penalty(similarity: np.ndarray, negative: Negative) -> np.ndarray:
    """Ressemblance de chaque artiste avec le plus proche de tes refus, pondérée par la force du refus.

    Le maximum plutôt que la somme : dix refus n'écrasent pas plus qu'un seul les artistes éloignés.
    """
    return (np.maximum(similarity, 0.0) * negative[1]).max(axis=1)


def _rejected(negative: Negative | None) -> list[int]:
    """Artistes rejetés en entier : jamais proposés (un titre rejeté seul ne fait que pénaliser)."""
    if negative is None:
        return []
    return [col for col, strength in zip(*negative, strict=True) if strength >= 1.0]


def _excluded(library: Library, cols: list[int], max_listeners: int | None, exclude: Iterable[int]) -> np.ndarray:
    excluded = np.zeros(library.matrix.shape[1], dtype=bool)
    excluded[cols] = True
    excluded[list(exclude)] = True
    if max_listeners:
        excluded |= library.listeners > max_listeners
    return excluded


def penalize_popularity(scores: np.ndarray, listeners: np.ndarray, discovery: float) -> np.ndarray:
    """Pénalise les artistes populaires : score / auditeurs^discovery (0 = aucun effet, 1 = fort).

    Un score négatif (ALS) est au contraire multiplié, pour que la pénalité l'enfonce aussi.
    """
    if discovery <= 0:
        return scores
    factor = np.power(np.maximum(listeners, 1).astype(np.float64), discovery)
    return np.where(scores > 0, scores / factor, scores * factor)


def _top(
    scores: np.ndarray,
    contributions: Callable[[np.ndarray], np.ndarray],
    library: Library,
    cols: list[int],
    n: int,
) -> list[Recommendation]:
    """Les n meilleurs scores, avec pour chacun les éléments de ton profil qui y contribuent le plus.

    `contributions(rangées)` donne la part de chaque élément du profil dans le score de ces rangées : calculée
    pour les n gagnants seulement, la matrice complète serait énorme avec des centaines de titres en profil.
    """
    n = min(n, int(np.isfinite(scores).sum()))
    best = np.argpartition(-scores, n - 1)[:n] if n else np.array([], dtype=int)
    best = best[np.argsort(-scores[best])]
    parts = contributions(best) if n else np.zeros((0, len(cols)))
    results = []
    for j, part in zip(best, parts, strict=True):
        order = np.argsort(-part)[:3]
        because = [library.names[cols[k]] for k in order if part[k] > 0]
        results.append(Recommendation(library.names[j], float(scores[j]), int(library.listeners[j]), because))
    return results


def _cosine_parts(library: Library) -> tuple[sp.csr_matrix, sp.csr_matrix]:
    """Matrice aux colonnes normées et matrice binaire (qui a écouté quoi), calculées une seule fois."""
    if library._cosine is None:
        x = library.matrix
        norms = np.sqrt(np.asarray(x.multiply(x).sum(axis=0)).ravel())
        norms[norms == 0] = 1.0
        normalized = (x @ sp.diags(1.0 / norms)).tocsr()
        binary = x.copy()
        binary.data[:] = 1.0
        library._cosine = (normalized, binary)
    return library._cosine


def recommend_cosine(
    library: Library,
    cols: list[int],
    weights: np.ndarray,
    n: int,
    shrink: float,
    max_listeners: int | None,
    discovery: float = 0.0,
    exclude: Iterable[int] = (),
    negative: Negative | None = None,
    avoid: float = 0.5,
) -> list[Recommendation]:
    """Score d'un artiste = somme pondérée de sa similarité cosinus avec chacun de tes artistes.

    La similarité est atténuée quand peu d'auditeurs sont en commun (c / (c + shrink)), pour éviter
    qu'un artiste écouté par deux personnes ressemble « parfaitement » à tout ce qu'elles écoutent.
    Les refus retirent `avoid` × la ressemblance avec le plus proche d'entre eux.
    """
    scores = np.zeros(library.matrix.shape[1])
    for start in range(0, len(cols), CHUNK):
        scores += _cosine_similarity(library, cols[start : start + CHUNK], shrink) @ weights[start : start + CHUNK]
    if negative is not None and avoid > 0:
        scores = scores - avoid * _avoid_penalty(_cosine_similarity(library, negative[0], shrink), negative)
    scores = penalize_popularity(scores, library.listeners, discovery)
    scores[_excluded(library, cols, max_listeners, [*exclude, *_rejected(negative)])] = -np.inf
    return _top(scores, lambda rows: _cosine_similarity(library, cols, shrink, rows) * weights, library, cols, n)


def _cosine_similarity(library: Library, cols: list[int], shrink: float, rows: np.ndarray | None = None) -> np.ndarray:
    """Similarité cosinus de chaque colonne (ou de `rows`) avec celles de `cols`, atténuée si peu d'auditeurs
    communs."""
    normalized, binary = _cosine_parts(library)
    left_n, left_b = (normalized, binary) if rows is None else (normalized[:, rows], binary[:, rows])
    similarity = np.asarray((left_n.T @ normalized[:, cols]).toarray())  # rangées × cols
    common = np.asarray((left_b.T @ binary[:, cols]).toarray())  # auditeurs en commun
    # Sans auditeur commun, la similarité est nulle ; le `where` évite 0 / 0 quand shrink vaut 0.
    similarity *= np.divide(common, common + shrink, out=np.zeros_like(common), where=common > 0)
    return similarity


def fit_als(library: Library, factors: int, iterations: int, alpha: float):
    """Factorise la matrice (ALS pour retours implicites) ; le modèle est gardé pour ces réglages."""
    params = (factors, iterations, alpha)
    if params not in library._als:
        from implicit.als import AlternatingLeastSquares
        from threadpoolctl import threadpool_limits

        # implicit parallélise lui-même : le pool de threads d'OpenBLAS le ralentirait.
        with threadpool_limits(1, "blas"):
            model = AlternatingLeastSquares(
                factors=factors, regularization=0.05, alpha=alpha, iterations=iterations, random_state=42
            )
            model.fit(library.matrix, show_progress=False)
        library._als[params] = model
    return library._als[params]


def recommend_als(
    library: Library,
    cols: list[int],
    weights: np.ndarray,
    n: int,
    max_listeners: int | None,
    factors: int,
    iterations: int,
    alpha: float,
    discovery: float = 0.0,
    exclude: Iterable[int] = (),
    negative: Negative | None = None,
    avoid: float = 0.5,
) -> list[Recommendation]:
    """Place ton profil dans l'espace latent du modèle ALS et classe les artistes par proximité."""
    model = fit_als(library, factors, iterations, alpha)

    # Ton profil, à l'échelle des lignes de la matrice (log des écoutes) : le poids moyen y vaut ~1.
    row = sp.csr_matrix(
        (weights * len(weights), (np.zeros(len(cols), dtype=int), cols)),
        shape=(1, library.matrix.shape[1]),
        dtype=np.float32,
    )
    user_vector = model.recalculate_user(0, row)
    item_factors = np.asarray(model.item_factors)
    scores = item_factors @ np.asarray(user_vector).ravel()
    unit = item_factors / np.maximum(np.linalg.norm(item_factors, axis=1, keepdims=True), 1e-9)
    if negative is not None and avoid > 0:
        # Dans l'espace latent, beaucoup d'artistes se ressemblent un peu : le carré ne garde que les proches.
        # La pénalité est mise à l'échelle des meilleurs scores, qui n'ont pas d'unité fixe en ALS.
        scale = max(float(np.percentile(scores, 99)), 1e-9)
        scores = scores - avoid * scale * _avoid_penalty(np.maximum(unit @ unit[negative[0]].T, 0.0) ** 2, negative)
    scores = penalize_popularity(scores, library.listeners, discovery)
    scores[_excluded(library, cols, max_listeners, [*exclude, *_rejected(negative)])] = -np.inf

    # Explication : proximité entre l'élément proposé et chacun des tiens dans l'espace latent.
    return _top(scores, lambda rows: (unit[rows] @ unit[cols].T) * weights, library, cols, n)


def limit_per_artist(results: list[Recommendation], cap: int, n: int) -> list[Recommendation]:
    """Matrice des titres : au plus `cap` titres par artiste, pour une liste variée, puis les n premiers."""
    kept, seen = [], {}
    for rec in results:
        artist = artist_key(rec.name.partition(TRACK_SEP)[0])
        if seen.get(artist, 0) < cap:
            seen[artist] = seen.get(artist, 0) + 1
            kept.append(rec)
            if len(kept) == n:
                break
    return kept
