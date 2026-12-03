import numpy as np

from tunearth.recommend import build_profile, penalize_popularity, recommend_cosine


def _names(results):
    return [r.name for r in results]


def test_cosine_never_recommends_your_own_artists(library):
    cols, weights, missing = build_profile(library, {"Slowdive": 1.0, "Inconnu": 1.0}, top=50)
    results = recommend_cosine(library, cols, weights, n=10, shrink=0.0, max_listeners=None)
    assert "Slowdive" not in _names(results)
    assert missing == ["Inconnu"]
    assert _names(results)[0] == "Ride"


def test_discovery_favours_less_popular_artists(library):
    cols, weights, _ = build_profile(library, {"Slowdive": 1.0, "Ride": 1.0}, top=50)
    plain = _names(recommend_cosine(library, cols, weights, n=2, shrink=0.0, max_listeners=None))
    digging = _names(recommend_cosine(library, cols, weights, n=2, shrink=0.0, max_listeners=None, discovery=1.0))
    assert plain[0] == "Cocteau Twins"
    assert digging[0] == "Chapterhouse"


def test_excluded_artists_are_skipped(library):
    cols, weights, _ = build_profile(library, {"Slowdive": 1.0}, top=50)
    excluded = [library.col("Ride")]
    results = recommend_cosine(library, cols, weights, n=10, shrink=0.0, max_listeners=None, exclude=excluded)
    assert "Ride" not in _names(results)


def test_penalty_pushes_negative_scores_further_down():
    scores = np.array([2.0, -2.0])
    listeners = np.array([4, 4])
    assert penalize_popularity(scores, listeners, 0.5).tolist() == [1.0, -4.0]
    assert penalize_popularity(scores, listeners, 0.0) is scores
