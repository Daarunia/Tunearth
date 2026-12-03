"""Goûts et refus : combine les artistes aimés, les artistes rejetés et les titres rejetés en deux profils."""

from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field

from .normalize import artist_key

# Un titre rejeté vaut un tiers d'artiste rejeté : trois titres d'un même artiste suffisent à l'écarter.
TRACK_DISLIKE = 1 / 3
# Pour un artiste que tu aimes, chaque titre rejeté retire autant de poids qu'un titre liké en apporte à peu près.
LIKED_TRACK_PENALTY = 1.0


@dataclass
class Dislikes:
    """Ce que tu n'aimes pas : des artistes entiers, ou seulement certains titres."""

    artists: set[str] = field(default_factory=set)
    tracks: list[tuple[str, str]] = field(default_factory=list)  # (artiste, titre)

    def update(self, other: Dislikes) -> None:
        self.artists |= other.artists
        self.tracks.extend(other.tracks)


def combine(tastes: Mapping[str, float], dislikes: Dislikes) -> tuple[dict[str, float], dict[str, float]]:
    """Profil positif (poids > 0) et profil négatif (force entre 0 et 1, 1 = artiste rejeté).

    - un artiste rejeté sort des goûts et vaut 1 ;
    - un titre rejeté d'un artiste aimé baisse son poids ; s'il tombe à zéro, l'artiste passe en négatif ;
    - les titres rejetés d'un autre artiste valent TRACK_DISLIKE chacun, jusqu'à 1.
    """
    rejected = {artist_key(name) for name in dislikes.artists}
    track_counts = Counter(artist_key(artist) for artist, _ in dict.fromkeys(dislikes.tracks))
    names: dict[str, str] = {}  # clé → graphie à renvoyer

    positives: dict[str, float] = {}
    for name, weight in tastes.items():
        key = artist_key(name)
        names.setdefault(key, name)
        if weight > 0 and key not in rejected:
            positives[key] = positives.get(key, 0.0) + weight

    negatives: dict[str, float] = {key: 1.0 for key in rejected}
    for name in dislikes.artists:
        names.setdefault(artist_key(name), name)
    for artist, _ in dislikes.tracks:
        names.setdefault(artist_key(artist), artist)

    for key, count in track_counts.items():
        if key in rejected:
            continue
        if key in positives:
            remaining = positives[key] - LIKED_TRACK_PENALTY * count
            if remaining > 0:
                positives[key] = remaining
                continue
            del positives[key]
        negatives[key] = min(1.0, TRACK_DISLIKE * count)

    return {names[k]: w for k, w in positives.items()}, {names[k]: w for k, w in negatives.items()}
