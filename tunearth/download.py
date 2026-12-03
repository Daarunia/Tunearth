"""Téléchargement des dumps incrémentaux de ListenBrainz (un par jour, licence CC0)."""

import hashlib
import re
import urllib.request
from dataclasses import dataclass
from pathlib import Path

BASE_URL = "https://data.metabrainz.org/pub/musicbrainz/listenbrainz/incremental/"
USER_AGENT = "tunearth/0.1 (script personnel)"
DUMP_DIR_RE = re.compile(r'href="(listenbrainz-dump-(\d+)-(\d{8})-\d{6}-incremental)/"')
# Chaque jour compte deux dumps : un vrai (~200 Mo) et un quasi vide (quelques Ko), qu'on ignore.
MIN_SIZE = 1_000_000
CHUNK = 1 << 20


@dataclass
class Dump:
    id: int
    date: str
    url: str
    filename: str


def _open(url: str, method: str = "GET", headers: dict | None = None):
    request = urllib.request.Request(url, method=method, headers={"User-Agent": USER_AGENT, **(headers or {})})
    return urllib.request.urlopen(request, timeout=60)


def list_dumps() -> list[Dump]:
    """Dumps incrémentaux disponibles, du plus récent au plus ancien."""
    with _open(BASE_URL) as response:
        html = response.read().decode("utf-8", "replace")
    dumps = []
    for dirname, dump_id, date in set(DUMP_DIR_RE.findall(html)):
        filename = dirname.replace("listenbrainz-dump-", "listenbrainz-listens-dump-", 1) + ".tar.zst"
        dumps.append(Dump(int(dump_id), date, f"{BASE_URL}{dirname}/{filename}", filename))
    return sorted(dumps, key=lambda d: d.id, reverse=True)


def _remote_size(url: str) -> int:
    with _open(url, method="HEAD") as response:
        return int(response.headers["Content-Length"])


def _download(url: str, target: Path, size: int) -> None:
    """Télécharge dans un fichier .part, en reprenant là où un téléchargement interrompu s'est arrêté."""
    part = target.with_name(target.name + ".part")
    start = part.stat().st_size if part.exists() else 0
    headers = {"Range": f"bytes={start}-"} if start else {}
    with _open(url, headers=headers) as response:
        if start and response.status != 206:
            start = 0  # le serveur ignore la reprise : on recommence
        done, next_report = start, 0.0
        with open(part, "ab" if start else "wb") as out:
            while chunk := response.read(CHUNK):
                out.write(chunk)
                done += len(chunk)
                if done / size >= next_report:
                    print(f"  {target.name} : {done / size:5.0%} ({done >> 20} / {size >> 20} Mo)", flush=True)
                    next_report += 0.1
    part.replace(target)


def _verify(url: str, target: Path) -> None:
    with _open(url) as response:
        expected = response.read().decode().split()[0].lower()
    digest = hashlib.sha256()
    with open(target, "rb") as f:
        while chunk := f.read(CHUNK):
            digest.update(chunk)
    if digest.hexdigest() != expected:
        target.unlink()
        raise RuntimeError(
            f"Somme SHA-256 incorrecte pour {target.name}, fichier supprimé : relance le téléchargement."
        )


def download_latest(days: int, dest: Path) -> list[Path]:
    """Télécharge les `days` derniers dumps incrémentaux dans `dest`, en sautant ceux déjà présents."""
    dest.mkdir(parents=True, exist_ok=True)
    files: list[Path] = []
    for dump in list_dumps():
        if len(files) >= days:
            break
        size = _remote_size(dump.url)
        if size < MIN_SIZE:
            continue
        target = dest / dump.filename
        if target.exists() and target.stat().st_size == size:
            print(f"Déjà présent : {dump.filename}")
        else:
            print(f"Téléchargement du dump du {dump.date} ({size >> 20} Mo)")
            _download(dump.url, target, size)
            _verify(dump.url + ".sha256", target)
        files.append(target)
    return files
