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


# Mentions d'édition, à retirer d'un titre : « Plush - 2017 Remaster », « Dam That River (2022 Remaster) ».
_EDITION = r"remaster(?:ed)?|remix(?:ed)?|demo|live|version|edit|mix|mono|stereo|anniversary|deluxe|single|radio|bonus"
_EDITION_DASH = re.compile(rf"\s+-\s+[^-]*\b(?:{_EDITION})\b.*$", re.IGNORECASE)
_EDITION_PAREN = re.compile(rf"\s*[(\[][^)\]]*\b(?:{_EDITION})\b[^)\]]*[)\]]", re.IGNORECASE)
# Séparateur entre artiste et titre dans le libellé d'un titre (caractère de contrôle : jamais dans un nom).
TRACK_SEP = "\x1f"


def title_key(title: str) -> str:
    """Clé de comparaison d'un titre : sans invités ni mention d'édition (remaster, démo, live…)."""
    title = unicodedata.normalize("NFKC", title)
    title = _FEAT_PAREN.sub("", title)
    title = _EDITION_PAREN.sub("", title)
    title = _EDITION_DASH.sub("", title)
    return _SPACES.sub(" ", title).strip().casefold()


def track_label(artist: str, title: str) -> str:
    """Libellé d'un titre dans la matrice des titres : « artiste␟titre »."""
    return f"{artist}{TRACK_SEP}{title}"


def track_key(label: str) -> str:
    """Clé de comparaison d'un libellé de titre ; vide si l'artiste ou le titre manque."""
    artist, _, title = label.partition(TRACK_SEP)
    artist, title = artist_key(artist), title_key(title)
    return f"{artist}{TRACK_SEP}{title}" if artist and title else ""
