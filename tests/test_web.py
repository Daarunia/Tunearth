import json
import urllib.error

import pytest
from starlette.testclient import TestClient

from tunearth.info import ArtistInfo
from tunearth.web import create_app


def _fake_fetch(url: str) -> dict:
    if "deezer.com/search/artist" in url:
        return {
            "data": [{"id": 7, "name": "Ride", "link": "https://deezer/7", "picture_medium": "p.jpg", "nb_fan": 42}]
        }
    if "deezer.com/artist/7/top" in url:
        return {"data": [{"title": "Vapour Trail", "preview": "https://preview.mp3", "link": "https://deezer/t"}]}
    if "musicbrainz.org" in url:
        tags = [{"name": "shoegaze", "count": 9}, {"name": "british", "count": 0}, {"name": "rock", "count": 2}]
        return {"artists": [{"id": "mbid", "name": "Ride", "score": 100, "country": "GB", "tags": tags}]}
    raise urllib.error.URLError("inattendu")


@pytest.fixture
def client(library, tmp_path):
    info = ArtistInfo(tmp_path / "cache", fetch=_fake_fetch)
    return TestClient(create_app(tmp_path, library=library, info=info, dist=None))


def test_recommend(client):
    response = client.post(
        "/api/recommend", json={"tastes": [{"name": "Slowdive", "weight": 2}], "n": 3, "exclude": ["Ride"]}
    )
    assert response.status_code == 200
    body = response.json()
    names = [r["name"] for r in body["results"]]
    assert "Slowdive" not in names and "Ride" not in names
    assert body["profile"] == 1
    assert body["results"][0]["because"] == ["Slowdive"]


def test_recommend_rejects_unknown_tastes(client):
    response = client.post("/api/recommend", json={"tastes": [{"name": "Personne"}]})
    assert response.status_code == 400
    assert "matrice" in response.json()["error"]


def test_search_puts_prefix_matches_first(client):
    names = [a["name"] for a in client.get("/api/artists", params={"q": "ra"}).json()]
    assert names[:2] == ["Rapper X", "Rapper Y"]


def test_import_spotify_json(client):
    content = json.dumps({"tracks": [{"artist": "Ride"}, {"artist": "Inconnu"}]})
    tastes = client.post("/api/import/spotify", content=content).json()["tastes"]
    assert {t["name"]: t["known"] for t in tastes} == {"Ride": True, "Inconnu": False}


def test_artist_info_is_cached(client, tmp_path):
    deezer = client.get("/api/artist-info", params={"name": "Ride", "source": "deezer"}).json()
    assert deezer["preview"]["title"] == "Vapour Trail"
    assert deezer["fans"] == 42
    mb = client.get("/api/artist-info", params={"name": "Ride", "source": "musicbrainz"}).json()
    assert mb["genres"] == ["shoegaze", "rock"]
    assert client.get("/api/artist-info", params={"name": "Ride"}).status_code == 400
    cached = json.loads((tmp_path / "cache" / "musicbrainz.json").read_text(encoding="utf-8"))
    assert cached["ride"]["id"] == "mbid"


def test_status_without_matrix(tmp_path):
    client = TestClient(create_app(tmp_path, dist=None))
    assert client.get("/api/status").json()["ready"] is False
