"""Normalisation des noms d'artistes, pour faire correspondre Spotify et ListenBrainz."""

import re
import unicodedata

# « Artiste feat. Autre » ou « Artiste (feat. Autre) » : on ne garde que l'artiste principal.
_FEAT_PAREN = re.compile(r"\s*[(\[](?:feat|ft|featuring)\.?\s.*?[)\]]", re.IGNORECASE)
_FEAT = re.compile(r"\s+(?:feat\.?|ft\.?|featuring)\s+.*$", re.IGNORECASE)
_SPACES = re.compile(r"\s+")


def artist_key(name: str) -> str:
    """Clé de comparaison d'un nom d'artiste : sans invités, espaces normalisés, insensible à la casse."""
    name = unicodedata.normalize("NFKC", name)
    name = _FEAT_PAREN.sub("", name)
    name = _FEAT.sub("", name)
    return _SPACES.sub(" ", name).strip().casefold()
