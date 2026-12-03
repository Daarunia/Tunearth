"""Recommandations d'artistes : similarité cosinus entre artistes, ou factorisation ALS (lib `implicit`)."""

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import scipy.sparse as sp

from .normalize import artist_key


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
    # Calculs réutilisés d'une recommandation à l'autre (serveur web) : voir _cosine_parts et fit_als.
    _cosine: tuple[sp.csr_matrix, sp.csr_matrix] | None = field(default=None, repr=False)
    _als: dict[tuple, object] = field(default_factory=dict, repr=False)

    def col(self, name: str) -> int | None:
        return self.key_to_col.get(artist_key(name))


@dataclass
class Recommendation:
    name: str
    score: float
    listeners: int
    because: list[str] = field(default_factory=list)


def load_library(data_dir: Path, min_listeners: int, min_user_artists: int) -> Library:
    """Charge la matrice et écarte les artistes trop confidentiels et les utilisateurs trop peu variés."""
    matrix_path = data_dir / "matrix.npz"
    if not matrix_path.exists():
        raise MissingMatrixError("Pas de matrice : lance d'abord « tunearth download » puis « build ».")
    matrix = sp.load_npz(matrix_path).tocsr().astype(np.float32)
    meta = json.loads((data_dir / "artists.json").read_text(encoding="utf-8"))
    return library_from_counts(matrix, meta["keys"], meta["names"], min_listeners, min_user_artists)


def library_from_counts(
    matrix: sp.csr_matrix, keys: list[str], names: list[str], min_listeners: int, min_user_artists: int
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
    return Library(matrix, kept_names, key_to_col, listeners)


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
    scores: np.ndarray, contributions: np.ndarray, library: Library, cols: list[int], n: int
) -> list[Recommendation]:
    """Les n meilleurs scores, avec pour chacun les artistes de ton profil qui y contribuent le plus."""
    n = min(n, int(np.isfinite(scores).sum()))
    best = np.argpartition(-scores, n - 1)[:n] if n else np.array([], dtype=int)
    best = best[np.argsort(-scores[best])]
    results = []
    for j in best:
        order = np.argsort(-contributions[j])[:3]
        because = [library.names[cols[k]] for k in order if contributions[j, k] > 0]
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
) -> list[Recommendation]:
    """Score d'un artiste = somme pondérée de sa similarité cosinus avec chacun de tes artistes.

    La similarité est atténuée quand peu d'auditeurs sont en commun (c / (c + shrink)), pour éviter
    qu'un artiste écouté par deux personnes ressemble « parfaitement » à tout ce qu'elles écoutent.
    """
    normalized, binary = _cosine_parts(library)
    similarity = np.asarray(normalized.T @ normalized[:, cols].toarray())  # artistes × tes artistes
    common = np.asarray(binary.T @ binary[:, cols].toarray())  # auditeurs en commun
    # Sans auditeur commun, la similarité est nulle ; le `where` évite 0 / 0 quand shrink vaut 0.
    similarity *= np.divide(common, common + shrink, out=np.zeros_like(common), where=common > 0)

    contributions = similarity * weights
    scores = penalize_popularity(contributions.sum(axis=1), library.listeners, discovery)
    scores[_excluded(library, cols, max_listeners, exclude)] = -np.inf
    return _top(scores, contributions, library, cols, n)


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
    scores = penalize_popularity(item_factors @ np.asarray(user_vector).ravel(), library.listeners, discovery)
    scores[_excluded(library, cols, max_listeners, exclude)] = -np.inf

    # Explication : proximité entre l'artiste proposé et chacun de tes artistes dans l'espace latent.
    unit = item_factors / np.maximum(np.linalg.norm(item_factors, axis=1, keepdims=True), 1e-9)
    contributions = (unit @ unit[cols].T) * weights
    return _top(scores, contributions, library, cols, n)
