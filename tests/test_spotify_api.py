import io
import json
import urllib.error
import urllib.parse

import pytest
from starlette.testclient import TestClient

from tunearth.spotify_api import NO_DEVICE, SCOPES, TOKEN, SpotifyAccount, SpotifyError, _challenge
from tunearth.web import create_app

CLIENT_ID = "0123456789abcdef0123456789abcdef"


class FakeSpotify:
    """Faux Spotify : jetons, recherche et playlists, avec les appels reçus."""

    def __init__(self):
        self.calls = []
        self.playlist_items = []
        self.liked = []
        self.scope = SCOPES
        self.devices = [
            {"id": "phone", "name": "Téléphone", "type": "Smartphone", "is_active": False},
            {"id": "pc", "name": "PC", "type": "Computer", "is_active": True},
            {"id": "tv", "name": "TV", "type": "TV", "is_active": False, "is_restricted": True},
        ]
        self.played = []

    def __call__(self, method, url, data=None, headers=None):
        self.calls.append((method, url, data, headers))
        if url == TOKEN:
            form = urllib.parse.parse_qs(data.decode())
            assert form["client_id"] == [CLIENT_ID]
            return {
                "access_token": "access",
                "expires_in": 3600,
                "refresh_token": "refresh",
                "scope": self.scope,
            }
        assert headers["Authorization"] == "Bearer access"
        if "/search?" in url:
            query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)["q"][0]
            if "Alison" in query:
                return {
                    "tracks": {
                        "items": [
                            {"uri": "spotify:track:cover", "name": "Alison", "artists": [{"name": "Someone"}]},
                            {"uri": "spotify:track:alison", "name": "Alison", "artists": [{"name": "Slowdive"}]},
                        ]
                    }
                }
            return {"tracks": {"items": []}}
        if url.endswith("/me/playlists"):
            assert json.loads(data)["public"] is False
            return {"id": "p1", "external_urls": {"spotify": "https://open.spotify.com/playlist/p1"}}
        if url.endswith("/me/player/devices"):
            return {"devices": self.devices}
        if "/me/player/play?" in url:
            device = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)["device_id"][0]
            self.played.append((device, json.loads(data)["uris"]))
            return {}
        if "/me/player/volume?" in url:
            self.volume = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
            return {}
        if "/me/library?" in url:
            assert method == "PUT" and data is None
            self.liked += urllib.parse.parse_qs(urllib.parse.urlparse(url).query)["uris"]
            return {}
        if url.endswith("/playlists/p1/items"):
            self.playlist_items += json.loads(data)["uris"]
            return {"snapshot_id": "s"}
        raise AssertionError(url)


@pytest.fixture
def account(tmp_path):
    fake = FakeSpotify()
    account = SpotifyAccount(tmp_path / "spotify.json", "http://127.0.0.1:8765/callback", fake, lambda _: None)
    account.set_client_id(CLIENT_ID)
    account.fake = fake
    return account


def _connect(account):
    params = urllib.parse.parse_qs(urllib.parse.urlparse(account.login_url()).query)
    account.finish_login("code", params["state"][0])
    return params


def test_login_uses_pkce_and_only_asks_for_private_playlists(account):
    params = _connect(account)
    assert params["code_challenge_method"] == ["S256"]
    assert set(params["scope"][0].split()) == {
        "playlist-modify-private",
        "user-library-modify",
        "user-modify-playback-state",
        "user-read-playback-state",
    }
    assert params["redirect_uri"] == ["http://127.0.0.1:8765/callback"]
    form = urllib.parse.parse_qs(account.fake.calls[0][2].decode())
    # Le verifier envoyé avec le code correspond au challenge annoncé à Spotify.
    assert _challenge(form["code_verifier"][0]) == params["code_challenge"][0]
    assert account.status() == {"configured": True, "connected": True, "can_like": True, "can_play": True}


def test_unknown_state_is_refused(account):
    account.login_url()
    with pytest.raises(SpotifyError):
        account.finish_login("code", "état-inventé")


def test_playlist_with_found_and_missing_tracks(account):
    _connect(account)
    result = account.create_playlist("Test", [("Slowdive", "Alison - 2005 Remaster"), ("Personne", "Rien")])
    assert result == {
        "url": "https://open.spotify.com/playlist/p1",
        "added": 1,
        "missing": [{"artist": "Personne", "title": "Rien"}],
    }
    # Le titre du bon artiste, pas la reprise.
    assert account.fake.playlist_items == ["spotify:track:alison"]


def test_expired_token_is_refreshed(account):
    _connect(account)
    data = json.loads(account.path.read_text())
    data["expires_at"] = 0
    account.path.write_text(json.dumps(data))
    account.create_playlist("Test", [("Slowdive", "Alison")])
    grants = [urllib.parse.parse_qs(c[2].decode())["grant_type"][0] for c in account.fake.calls if c[1] == TOKEN]
    assert grants == ["authorization_code", "refresh_token"]


def test_forbidden_explains_premium_and_user_management(account):
    _connect(account)

    def forbidden(method, url, data=None, headers=None):
        raise urllib.error.HTTPError(url, 403, "Forbidden", {}, io.BytesIO(b""))

    account._http = forbidden
    with pytest.raises(SpotifyError, match="Premium"):
        account.find_track("Slowdive", "Alison")


def test_invalid_client_id_is_refused(account):
    with pytest.raises(SpotifyError):
        account.set_client_id("pas-un-client-id")


def test_web_flow(account, library, tmp_path):
    client = TestClient(create_app(tmp_path, library=library, dist=None, spotify=account), follow_redirects=False)
    off = {"configured": True, "connected": False, "can_like": False, "can_play": False}
    assert client.get("/api/spotify").json() == off
    like = {"artist": "Slowdive", "title": "Alison"}
    assert client.post("/api/spotify/like", json=like).json() == {"liked": False, "reason": "not_allowed"}

    login = client.get("/api/spotify/login")
    assert login.status_code in (302, 307)
    state = urllib.parse.parse_qs(urllib.parse.urlparse(login.headers["location"]).query)["state"][0]
    callback = client.get("/callback", params={"code": "code", "state": state})
    assert callback.headers["location"] == "/?spotify=connected"
    assert client.get("/api/spotify").json()["connected"] is True

    tracks = [{"artist": "Slowdive", "title": "Alison"}]
    assert client.post("/api/spotify/playlist", content=b"x", headers={"content-type": "text/plain"}).status_code == 415
    body = client.post("/api/spotify/playlist", json={"name": "Ma playlist", "tracks": tracks}).json()
    assert body["added"] == 1

    assert client.post("/api/spotify/like", json=like).json() == {"liked": True, "reason": None}
    assert client.post("/api/spotify/like", json={"artist": "Personne", "title": "Rien"}).json() == {
        "liked": False,
        "reason": "not_found",
    }
    assert client.get("/api/spotify/devices").json()[0]["id"] == "pc"
    played = client.post("/api/spotify/play", json={"tracks": tracks, "device_id": "phone"}).json()
    assert played == {"played": 1, "missing": []}
    assert account.fake.played[-1] == ("phone", ["spotify:track:alison"])
    assert client.delete("/api/spotify").json() == off


def test_refused_consent_goes_back_to_the_page(account, library, tmp_path):
    client = TestClient(create_app(tmp_path, library=library, dist=None, spotify=account), follow_redirects=False)
    assert client.get("/callback", params={"error": "access_denied"}).headers["location"] == "/?spotify=refused"


def test_like_saves_the_track_in_liked_songs(account):
    _connect(account)
    assert account.like_track("Slowdive", "Alison") is True
    assert account.fake.liked == ["spotify:track:alison"]
    assert account.like_track("Personne", "Rien") is False


def test_an_older_connection_without_the_like_permission_must_reconnect(account):
    account.fake.scope = "playlist-modify-private"
    _connect(account)
    assert account.status()["can_like"] is False
    with pytest.raises(SpotifyError, match="Reconnecte"):
        account.like_track("Slowdive", "Alison")


def test_play_goes_to_the_active_device_and_reports_missing_tracks(account):
    _connect(account)
    devices = account.devices()
    # L'appareil actif d'abord ; un appareil « restreint » (non pilotable) n'est pas proposé.
    assert [d["id"] for d in devices] == ["pc", "phone"]
    result = account.play([("Slowdive", "Alison"), ("Personne", "Rien")])
    assert result == {"played": 1, "missing": [{"artist": "Personne", "title": "Rien"}]}
    assert account.fake.played == [("pc", ["spotify:track:alison"])]


def test_found_tracks_are_not_searched_again(account):
    _connect(account)
    account.play([("Slowdive", "Alison")])
    searches = sum("/search?" in c[1] for c in account.fake.calls)
    account.play([("Slowdive", "Alison - 2005 Remaster")])  # même titre, autre édition
    assert sum("/search?" in c[1] for c in account.fake.calls) == searches


def test_play_without_any_open_device_explains_what_to_do(account):
    _connect(account)
    account.fake.devices = []
    with pytest.raises(SpotifyError, match="Aucun appareil"):
        account.play([("Slowdive", "Alison")])

    def no_active_device(method, url, data=None, headers=None):
        # Spotify répond 404 quand l'appareil demandé n'est plus ouvert.
        if "/me/player/play" in url:
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, io.BytesIO(b""))
        return account.fake(method, url, data, headers)

    account._http = no_active_device
    with pytest.raises(SpotifyError) as error:
        account.play([("Slowdive", "Alison")], device_id="pc")
    assert str(error.value) == NO_DEVICE


def test_older_connection_must_reconnect_to_play(account):
    account.fake.scope = "playlist-modify-private user-library-modify"
    _connect(account)
    assert account.status()["can_play"] is False
    with pytest.raises(SpotifyError, match="Reconnecte"):
        account.play([("Slowdive", "Alison")])


def test_volume_is_clamped_and_sent_to_the_device(account, library, tmp_path):
    _connect(account)
    client = TestClient(create_app(tmp_path, library=library, dist=None, spotify=account))
    assert client.post("/api/spotify/volume", json={"percent": 140, "device_id": "pc"}).json() == {"volume": 100}
    assert account.fake.volume == {"volume_percent": ["100"], "device_id": ["pc"]}
