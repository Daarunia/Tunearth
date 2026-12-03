import numpy as np
import pytest
import scipy.sparse as sp

from tunearth.normalize import track_key, track_label
from tunearth.recommend import library_from_counts

# Deux « scènes » d'auditeurs : shoegaze (A, B, C, D) et rap (X, Y). D est confidentiel, C très écouté.
ARTISTS = ["Slowdive", "Ride", "Cocteau Twins", "Chapterhouse", "Rapper X", "Rapper Y"]


def _counts() -> sp.csr_matrix:
    rows = []
    for _ in range(20):  # fans de shoegaze grand public
        rows.append([5, 3, 4, 0, 0, 0])
    for _ in range(4):  # fans pointus
        rows.append([6, 4, 0, 5, 0, 0])
    for _ in range(30):  # Cocteau Twins écouté par tout le monde, y compris les fans de rap
        rows.append([0, 0, 2, 0, 5, 4])
    return sp.csr_matrix(np.array(rows, dtype=np.float32))


@pytest.fixture
def library():
    keys = [name.casefold() for name in ARTISTS]
    return library_from_counts(_counts(), keys, ARTISTS, min_listeners=1, min_user_artists=1)


# Les mêmes auditeurs, vus titre par titre : un titre par colonne de la matrice des artistes.
TRACKS = [
    track_label("Slowdive", "Alison"),
    track_label("Ride", "Vapour Trail"),
    track_label("Cocteau Twins", "Heaven or Las Vegas"),
    track_label("Chapterhouse", "Pearl"),
    track_label("Rapper X", "Hit"),
    track_label("Rapper Y", "Other Hit"),
]


@pytest.fixture
def track_library():
    keys = [track_key(label) for label in TRACKS]
    return library_from_counts(_counts(), keys, TRACKS, min_listeners=1, min_user_artists=1, key=track_key)
