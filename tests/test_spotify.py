import json
import math
import zipfile

import pytest

from tunearth.normalize import track_label
from tunearth.spotify import LIKED_TRACK_WEIGHT, LIKED_WEIGHT, SpotifyExportError, load_spotify


def _zip(tmp_path, files: dict) -> object:
    path = tmp_path / "my_spotify_data.zip"
    with zipfile.ZipFile(path, "w") as archive:
        for name, content in files.items():
            archive.writestr(f"Spotify Account Data/{name}", json.dumps(content))
    return path


def test_history_and_liked_tracks_are_combined(tmp_path):
    path = _zip(
        tmp_path,
        {
            "StreamingHistory_music_0.json": [
                {"artistName": "Slowdive", "msPlayed": 60_000},
                {"artistName": "Slowdive", "msPlayed": 10_000},  # passé : ignoré
                {"artistName": None, "msPlayed": 600_000},  # podcast
            ],
            "YourLibrary.json": {
                "tracks": [{"artist": "Slowdive"}, {"artist": "Ride"}, {"artist": "Ride"}],
                "artists": [{"name": "Chapterhouse"}],
            },
            "Userdata.json": {"username": "ignoré"},
        },
    )
    weights = load_spotify(path).weights
    assert weights["Slowdive"] == pytest.approx(math.log1p(1) + LIKED_WEIGHT * math.log1p(1))
    assert weights["Ride"] == pytest.approx(LIKED_WEIGHT * math.log1p(2))
    assert weights["Chapterhouse"] > 0
    assert set(weights) == {"Slowdive", "Ride", "Chapterhouse"}


def test_track_weights_combine_listening_time_and_likes(tmp_path):
    path = _zip(
        tmp_path,
        {
            "StreamingHistory_music_0.json": [
                {"artistName": "Slowdive", "trackName": "Alison", "msPlayed": 120_000},
                {"artistName": "Slowdive", "trackName": "Alison", "msPlayed": 60_000},
                {"artistName": "Ride", "trackName": "Vapour Trail", "msPlayed": 5_000},  # passé : ignoré
            ],
            "YourLibrary.json": {"tracks": [{"artist": "Slowdive", "track": "Alison"}, {"artist": "Ride"}]},
        },
    )
    tracks = load_spotify(path).tracks
    assert tracks == {track_label("Slowdive", "Alison"): pytest.approx(math.log1p(3) + LIKED_TRACK_WEIGHT)}


def test_extended_history_json_file(tmp_path):
    path = tmp_path / "Streaming_History_Audio_2024.json"
    path.write_text(json.dumps([{"master_metadata_album_artist_name": "Ride", "ms_played": 120_000}]))
    assert load_spotify(path).weights["Ride"] == pytest.approx(math.log1p(2))


def test_export_without_useful_file_is_rejected(tmp_path):
    with pytest.raises(SpotifyExportError):
        load_spotify(_zip(tmp_path, {"Userdata.json": {}}))


def test_unreadable_file_is_rejected(tmp_path):
    path = tmp_path / "export.json"
    path.write_text("pas du json")
    with pytest.raises(SpotifyExportError):
        load_spotify(path)


def test_hidden_banned_and_skipped_tracks_become_dislikes(tmp_path):
    def skip(track, ms=4_000):
        return {
            "master_metadata_album_artist_name": "Korn",
            "master_metadata_track_name": track,
            "ms_played": ms,
            "reason_end": "fwdbtn",
            "skipped": True,
        }

    path = _zip(
        tmp_path,
        {
            "YourLibrary.json": {
                "tracks": [{"artist": "Deftones", "track": "Digital Bath"}],
                "bannedTracks": [{"artist": "Deftones", "track": "Change"}],
                "bannedArtists": [{"name": "Nickelback"}],
            },
            "Streaming_History_Audio_2024_0.json": [
                skip("Freak on a Leash"),
                skip("Freak on a Leash"),  # zappé deux fois, jamais écouté : rejeté
                skip("Blind"),
                skip("Blind"),
                {**skip("Blind", ms=200_000), "reason_end": "trackdone", "skipped": False},  # écouté une fois
                skip("Got the Life"),  # zappé une seule fois
            ],
        },
    )
    export = load_spotify(path)
    assert export.dislikes.artists == {"Nickelback"}
    assert export.dislikes.tracks == [("Deftones", "Change"), ("Korn", "Freak on a Leash")]
    assert export.weights["Deftones"] > 0
