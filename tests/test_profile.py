import pytest

from tunearth.profile import LIKED_TRACK_PENALTY, TRACK_DISLIKE, Dislikes, combine


def test_rejected_artist_leaves_tastes_and_counts_fully():
    positives, negatives = combine({"Slowdive": 3.0, "Korn": 2.0}, Dislikes({"korn"}))
    assert positives == {"Slowdive": 3.0}
    assert negatives == {"Korn": 1.0}


def test_disliked_track_of_a_liked_artist_only_lowers_its_weight():
    positives, negatives = combine({"Deftones": 3.0}, Dislikes(tracks=[("Deftones", "Change")]))
    assert positives == {"Deftones": pytest.approx(3.0 - LIKED_TRACK_PENALTY)}
    assert negatives == {}


def test_liked_artist_becomes_negative_when_too_many_tracks_are_disliked():
    tracks = [("Deftones", "A"), ("Deftones", "B")]
    positives, negatives = combine({"Deftones": 1.5, "Tool": 1.0}, Dislikes(tracks=tracks))
    assert positives == {"Tool": 1.0}
    assert negatives == {"Deftones": pytest.approx(2 * TRACK_DISLIKE)}


def test_disliked_tracks_add_up_to_a_full_dislike():
    tracks = [("Nickelback", t) for t in "ABCD"] + [("Nickelback", "A")]  # doublon ignoré
    _, negatives = combine({"Tool": 1.0}, Dislikes(tracks=tracks))
    assert negatives == {"Nickelback": 1.0}
