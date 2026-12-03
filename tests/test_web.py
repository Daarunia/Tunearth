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
    if "deezer.com/search/track" in url:
        return {
            "data": [
                {"title": "Inconnu", "artist": {"name": "Ryde"}},
                {"id": 70, "title": "Vapour Trail", "artist": {"name": "Ride"}, "album": {"title": "Nowhere"}},
                {"title": "Vapour trail", "artist": {"name": "RIDE"}},  # autre édition : doublon
                {"title": "Sans artiste"},
            ]
        }
    if "deezer.com/track/70" in url:
        return {"id": 70, "preview": "https://track-preview.mp3"}
    if "deezer.com/artist/7/top" in url:
        return {"data": [{"title": "Vapour Trail", "preview": "https://preview.mp3", "link": "https://deezer/t"}]}
    if "musicbrainz.org" in url:
        tags = [{"name": "shoegaze", "count": 9}, {"name": "british", "count": 0}, {"name": "rock", "count": 2}]
        return {"artists": [{"id": "mbid", "name": "Ride", "score": 100, "country": "GB", "tags": tags}]}
    raise urllib.error.URLError("inattendu")


@pytest.fixture
def client(library, track_library, tmp_path):
    info = ArtistInfo(tmp_path / "cache", fetch=_fake_fetch)
    app = create_app(tmp_path, library=library, info=info, dist=None, track_library=track_library)
    return TestClient(app)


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


def test_recommend_never_suggests_your_artists_beyond_the_profile(client):
    # Avec top=1, seul Slowdive forme le profil ; Ride, aimé aussi, ne doit pas revenir en recommandation.
    tastes = [{"name": "Slowdive", "weight": 5}, {"name": "Ride", "weight": 1}]
    body = client.post("/api/recommend", json={"tastes": tastes, "top": 1, "n": 10}).json()
    assert body["profile"] == 1
    assert "Ride" not in [r["name"] for r in body["results"]]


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


def test_recommend_with_dislikes(client):
    response = client.post(
        "/api/recommend",
        json={
            "tastes": [{"name": "Slowdive", "weight": 1}, {"name": "Ride", "weight": 1}],
            "dislikes": {"artists": ["Rapper X"], "tracks": [{"artist": "Rapper Y", "title": "Un titre"}]},
            "avoid": 1.0,
            "n": 4,
        },
    )
    assert response.status_code == 200
    names = [r["name"] for r in response.json()["results"]]
    assert names[0] == "Chapterhouse"
    assert "Rapper X" not in names


def test_recommend_refuses_when_everything_is_disliked(client):
    response = client.post("/api/recommend", json={"tastes": [{"name": "Ride"}], "dislikes": {"artists": ["ride"]}})
    assert response.status_code == 400


def test_search_tracks(client):
    # Les titres d'artistes absents de la matrice sont signalés, et rangés après les autres.
    assert client.get("/api/tracks", params={"q": "vapour"}).json() == [
        {"artist": "Ride", "title": "Vapour Trail", "known": True},
        {"artist": "Ryde", "title": "Inconnu", "known": False},
    ]


def test_recommend_tracks_from_liked_tracks(client):
    payload = {"mode": "tracks", "tracks": [{"artist": "Slowdive", "title": "Alison - 2005 Remaster"}], "n": 3}
    body = client.post("/api/recommend", json=payload).json()
    # Le remaster retombe sur le titre de la matrice : il est reconnu, et jamais reproposé.
    assert body["profile"] == 1 and body["missing"] == []
    first = body["results"][0]
    assert (first["name"], first["title"]) == ("Ride", "Vapour Trail")
    assert first["because"] == [{"artist": "Slowdive", "title": "Alison"}]
    assert "Slowdive" not in [r["name"] for r in body["results"]]


def test_recommend_tracks_skips_known_and_disliked_artists(client):
    payload = {
        "mode": "tracks",
        "tracks": [{"artist": "Slowdive", "title": "Alison"}],
        "tastes": [{"name": "Ride"}],
        "dislikes": {"artists": ["Chapterhouse"], "tracks": []},
    }
    names = [r["name"] for r in client.post("/api/recommend", json=payload).json()["results"]]
    assert names and not {"Ride", "Chapterhouse", "Slowdive"} & set(names)
    # Sans « fresh », les artistes que tu connais reviennent ; ceux que tu rejettes, jamais.
    names = [r["name"] for r in client.post("/api/recommend", json={**payload, "fresh": False}).json()["results"]]
    assert "Ride" in names and "Chapterhouse" not in names


def test_recommend_tracks_needs_liked_tracks(client):
    response = client.post("/api/recommend", json={"mode": "tracks", "tracks": []})
    assert response.status_code == 400


def test_track_info(client):
    info = client.get("/api/track-info", params={"artist": "Ride", "title": "Vapour Trail"}).json()
    assert info == {
        "cover": None,
        "album": "Nowhere",
        "deezer": None,
        "preview": "https://track-preview.mp3",
    }


def test_profile_is_saved_on_the_server(client, tmp_path):
    assert client.get("/api/profile").json() == {}
    profile = {"tastes": [{"name": "Ride", "weight": 3}], "settings": {"mode": "tracks"}, "secret": "ignoré"}
    assert client.put("/api/profile", json=profile).status_code == 200
    assert client.get("/api/profile").json() == {
        "tastes": [{"name": "Ride", "weight": 3}],
        "settings": {"mode": "tracks"},
    }
    assert (tmp_path / "profile.json").exists()


def test_profile_must_be_json(client):
    # Un formulaire d'un autre site n'a pas besoin de permission CORS : il est refusé.
    response = client.put("/api/profile", content=b"tastes=x", headers={"content-type": "text/plain"})
    assert response.status_code == 415
    assert client.put("/api/profile", json=["pas un objet"]).status_code == 400


def test_unknown_host_is_refused(client):
    assert client.get("/api/profile", headers={"host": "evil.example"}).status_code == 400
