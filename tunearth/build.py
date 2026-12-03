"""Construction des matrices utilisateurs × artistes et utilisateurs × titres à partir des dumps ListenBrainz.

Chaque dump est d'abord résumé dans un fichier « part » (nombre d'écoutes par couple utilisateur/artiste,
ou utilisateur/titre), ce qui évite de relire les gros fichiers quand on ajoute des jours. Les parts sont
ensuite fusionnées.
"""

import json
import os
import tarfile
import time
from pathlib import Path

import numpy as np
import scipy.sparse as sp

from .normalize import artist_key, track_key, track_label

ARTISTS, TRACKS = "artists", "tracks"
# Un titre écouté par une seule personne dans la journée n'apporte presque rien et alourdirait la part :
# il n'est pas gardé (un artiste, lui, l'est toujours).
MIN_TRACK_LISTENERS_PER_DUMP = 2


def _raw(meta: dict, kind: str) -> str | None:
    """Nom brut de l'artiste, ou libellé brut du titre (« artiste␟titre »), d'une écoute."""
    artist = meta.get("artist_name")
    if kind == ARTISTS:
        return artist
    title = meta.get("track_name")
    return track_label(artist.strip(), title.strip()) if artist and title else None


def _part_paths(dump: Path, parts_dir: Path) -> tuple[Path, Path]:
    stem = dump.name.removesuffix(".tar.zst")
    return parts_dir / f"{stem}.npz", parts_dir / f"{stem}.json"


def parse_dump(dump: Path, parts_dir: Path, kind: str = ARTISTS) -> Path:
    """Compte les écoutes par (utilisateur, artiste) ou (utilisateur, titre) d'un dump, enregistrées dans une part."""
    key_of = artist_key if kind == ARTISTS else track_key
    npz_path, vocab_path = _part_paths(dump, parts_dir)
    if npz_path.exists() and vocab_path.exists():
        print(f"Déjà analysé : {dump.name}")
        return npz_path

    parts_dir.mkdir(parents=True, exist_ok=True)
    raw_to_id: dict[str, int] = {}  # nom brut → identifiant, pour ne normaliser chaque nom qu'une fois
    key_to_id: dict[str, int] = {}
    raw_counts: dict[str, int] = {}  # pour afficher la graphie la plus fréquente de chaque artiste
    keys: list[str] = []
    counts: dict[int, int] = {}  # (user_id << 32 | artiste) → nombre d'écoutes
    lines = 0
    started = time.monotonic()

    print(f"Analyse de {dump.name} ({'artistes' if kind == ARTISTS else 'titres'})")
    with tarfile.open(dump, mode="r|zst") as tar:
        for member in tar:
            if not member.name.endswith(".listens"):
                continue
            stream = tar.extractfile(member)
            for line in stream:
                lines += 1
                if lines % 1_000_000 == 0:
                    print(f"  {lines // 1_000_000} M écoutes ({time.monotonic() - started:.0f} s)", flush=True)
                try:
                    listen = json.loads(line)
                    user_id = listen["user_id"]
                    raw = _raw(listen["track_metadata"], kind)
                except ValueError, KeyError, TypeError, AttributeError:
                    continue
                if not raw:
                    continue
                artist_id = raw_to_id.get(raw)
                if artist_id is None:
                    key = key_of(raw)
                    if not key:
                        continue
                    artist_id = key_to_id.get(key)
                    if artist_id is None:
                        artist_id = key_to_id[key] = len(keys)
                        keys.append(key)
                    raw_to_id[raw] = artist_id
                raw_counts[raw] = raw_counts.get(raw, 0) + 1
                packed = (user_id << 32) | artist_id
                counts[packed] = counts.get(packed, 0) + 1

    best: dict[int, tuple[int, str]] = {}
    for raw, count in raw_counts.items():
        artist_id = raw_to_id[raw]
        if artist_id not in best or count > best[artist_id][0]:
            best[artist_id] = (count, raw.strip())
    names = [best[i][1] for i in range(len(keys))]
    name_counts = [best[i][0] for i in range(len(keys))]

    packed = np.fromiter(counts.keys(), dtype=np.int64, count=len(counts))
    values = np.fromiter(counts.values(), dtype=np.int32, count=len(counts))
    ids = (packed & 0xFFFFFFFF).astype(np.int32)
    if kind == TRACKS:
        # Chaque couple est un auditeur distinct : on compte les auditeurs par titre et on écarte les isolés.
        kept = np.bincount(ids, minlength=len(keys)) >= MIN_TRACK_LISTENERS_PER_DUMP
        remap = np.cumsum(kept) - 1
        rows = kept[ids]
        packed, values, ids = packed[rows], values[rows], remap[ids[rows]].astype(np.int32)
        keys = [k for k, keep in zip(keys, kept, strict=True) if keep]
        names = [n for n, keep in zip(names, kept, strict=True) if keep]
        name_counts = [c for c, keep in zip(name_counts, kept, strict=True) if keep]
    vocab = {"keys": keys, "names": names, "name_counts": name_counts}
    vocab_path.write_text(json.dumps(vocab, ensure_ascii=False), encoding="utf-8")
    tmp = npz_path.with_name(npz_path.stem + ".tmp.npz")
    np.savez_compressed(tmp, users=packed >> 32, artists=ids, counts=values)
    os.replace(tmp, npz_path)
    label = "artistes" if kind == ARTISTS else "titres"
    print(f"  {lines:,} écoutes, {len(keys):,} {label}, {len(values):,} couples ({time.monotonic() - started:.0f} s)")
    return npz_path


def merge_parts(parts_dir: Path, data_dir: Path, kind: str = ARTISTS) -> None:
    """Fusionne les parts en une matrice creuse (matrix.npz + artists.json, ou tracks/matrix.npz + tracks.json)."""
    parts = sorted(parts_dir.glob("*.npz"))
    if not parts:
        raise SystemExit("Aucune part à fusionner : lance d'abord « download » puis « build ».")

    key_to_col: dict[str, int] = {}
    keys: list[str] = []
    names: list[str] = []
    name_counts: list[int] = []
    users, cols, values = [], [], []
    for part in parts:
        vocab = json.loads(part.with_suffix(".json").read_text(encoding="utf-8"))
        part_counts = vocab.get("name_counts") or [0] * len(vocab["keys"])
        remap = np.empty(len(vocab["keys"]), dtype=np.int64)
        for i, (key, name, count) in enumerate(zip(vocab["keys"], vocab["names"], part_counts, strict=True)):
            col = key_to_col.get(key)
            if col is None:
                col = key_to_col[key] = len(keys)
                keys.append(key)
                names.append(name)
                name_counts.append(count)
            elif count > name_counts[col]:
                names[col], name_counts[col] = name, count
            remap[i] = col
        with np.load(part) as data:
            users.append(data["users"])
            cols.append(remap[data["artists"]])
            values.append(data["counts"])

    user_ids, rows = np.unique(np.concatenate(users), return_inverse=True)
    matrix = sp.coo_matrix(
        (np.concatenate(values).astype(np.float32), (rows, np.concatenate(cols))),
        shape=(len(user_ids), len(keys)),
    ).tocsr()  # additionne les couples présents dans plusieurs dumps
    matrix.sum_duplicates()

    out = data_dir if kind == ARTISTS else data_dir / TRACKS
    out.mkdir(parents=True, exist_ok=True)
    sp.save_npz(out / "matrix.npz", matrix)
    (out / f"{kind}.json").write_text(json.dumps({"keys": keys, "names": names}, ensure_ascii=False), encoding="utf-8")
    label = "artistes" if kind == ARTISTS else "titres"
    print(
        f"Matrice : {matrix.shape[0]:,} utilisateurs × {matrix.shape[1]:,} {label}, "
        f"{matrix.nnz:,} couples ({len(parts)} dumps)"
    )
