import pytest

from tunearth.normalize import title_key, track_key, track_label


@pytest.mark.parametrize(
    ("title", "key"),
    [
        ("Phantom of the Opera - 2015 Remaster", "phantom of the opera"),
        ("Dam That River (2022 Remaster)", "dam that river"),
        ("Wicked Garden - Live at Castaic Lake, 7/2/93", "wicked garden"),
        ("Sea Of Sorrow - Demo", "sea of sorrow"),
        ("Pull Me Under - Single Edit", "pull me under"),
        ("Song (feat. Someone)", "song"),
        # Parenthèses et tirets qui font partie du titre : gardés.
        ("Break on Through (To the Other Side)", "break on through (to the other side)"),
        ("Mix-Up", "mix-up"),
    ],
)
def test_title_key_drops_edition_mentions(title, key):
    assert title_key(title) == key


def test_track_key_needs_artist_and_title():
    assert track_key(track_label("Alice In Chains", "Nutshell")) == track_key(
        track_label("alice in chains", "NUTSHELL")
    )
    assert track_key(track_label("", "Nutshell")) == ""
