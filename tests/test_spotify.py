import json
import math
import zipfile

import pytest

from tunearth.spotify import LIKED_WEIGHT, SpotifyExportError, load_spotify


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
    weights = load_spotify(path)
    assert weights["Slowdive"] == pytest.approx(math.log1p(1) + LIKED_WEIGHT * math.log1p(1))
    assert weights["Ride"] == pytest.approx(LIKED_WEIGHT * math.log1p(2))
    assert weights["Chapterhouse"] > 0
    assert set(weights) == {"Slowdive", "Ride", "Chapterhouse"}


def test_extended_history_json_file(tmp_path):
    path = tmp_path / "Streaming_History_Audio_2024.json"
    path.write_text(json.dumps([{"master_metadata_album_artist_name": "Ride", "ms_played": 120_000}]))
    assert load_spotify(path)["Ride"] == pytest.approx(math.log1p(2))


def test_export_without_useful_file_is_rejected(tmp_path):
    with pytest.raises(SpotifyExportError):
        load_spotify(_zip(tmp_path, {"Userdata.json": {}}))


def test_unreadable_file_is_rejected(tmp_path):
    path = tmp_path / "export.json"
    path.write_text("pas du json")
    with pytest.raises(SpotifyExportError):
        load_spotify(path)
