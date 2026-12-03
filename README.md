<p align="center">
  <img src="docs/banner.svg" alt="Tunearth — unearth the music the algorithms bury" width="760">
</p>

# Tunearth — unearth the music the algorithms bury

> Find artists you will actually love, computed on your own machine from open listening data instead of a streaming service's playlist engine.

[![Tests](https://github.com/Daarunia/Tunearth/actions/workflows/tests.yml/badge.svg)](https://github.com/Daarunia/Tunearth/actions/workflows/tests.yml)
[![License](https://img.shields.io/github/license/Daarunia/Tunearth)](LICENSE)

Streaming recommendations tend to loop back to the same few hundred popular artists. **Tunearth** (*tune* + *unearth*) digs underneath: it looks at what people with tastes close to yours really listen to, then lets you push the results towards the obscure end with a single slider. Everything is computed locally from the public [ListenBrainz](https://listenbrainz.org) listening dumps: no account, no API key, no tracking.

<!-- Capture d'écran : enregistrer l'interface en docs/screenshot.png puis décommenter.
<p align="center">
  <img alt="Tunearth web interface: your artists on the left, recommended artists with photos, genres and audio previews on the right" src="docs/screenshot.png">
</p>
-->

## Features

- **Your real tastes**: drop your Spotify data export (liked songs, followed artists and listening history) or type a few artists. No Spotify developer app needed.
- **Artists or songs**: the *Songs* mode starts from the songs you liked and finds the ones the same listeners play, by default from artists you don't know yet, two per artist at most. Copy the list or download it, then paste it into a converter such as TuneMyMusic or Soundiiz to get a Spotify playlist.
- **Two engines**: *Neighbours* (artist-to-artist cosine similarity over shared listeners) and *Deep* (ALS matrix factorization, often sharper on niche genres).
- **Discovery slider**: from *Familiar* to *Obscure*, popular artists are progressively penalized instead of cut off at a hard threshold.
- **Explained results**: every recommendation tells you which of your artists lead to it.
- **Listen before you dig**: artist photo and a 30-second preview from Deezer, genres from MusicBrainz.
- **Feedback loop**: *Like* adds an artist to your tastes, *Not for me* rejects it; results update instantly.
- **Dislikes, by artist or by song**: a rejected artist is never suggested and its close neighbours move down; a single disliked song weighs a third of that and keeps the artist in play. The *Avoid* slider sets how hard. Songs you hid and artists you blocked in Spotify, and songs you keep skipping in the extended history, are imported as dislikes.
- **Shareable selections**: `http://127.0.0.1:8765/?artists=Slowdive,Duster` opens the page with those artists.
- **Command line** too, with CSV export.

## How it works

```
ListenBrainz daily dumps ──► user × artist matrix ──► cosine similarity or ALS ──► popularity penalty ──► ranked artists
                                                         ▲                                                  │
Spotify export / your artists ──► weighted taste profile ┘                     Deezer (photo, preview) ◄──┤
                                                                               MusicBrainz (genres)   ◄──┘
```

1. `download` fetches the daily incremental listen dumps published by the MetaBrainz Foundation (CC0, ~250 MB a day, verified with SHA-256).
2. `build` streams each archive, counts listens per user and artist, and per user and song, into compact summaries, then merges every day into two sparse matrices. Names are normalized (case, spacing, featured artists, and for songs the edition notes such as "2015 Remaster" or "Demo") so Spotify and ListenBrainz spellings match.
3. Your profile weighs each artist by listening time, liked songs and follows, all on a log scale so one artist on repeat does not drown the others.
4. Dislikes form a negative profile: each artist loses `avoid × similarity` to the closest thing you rejected, weighted by how strongly you rejected it (1 for an artist, ⅓ per song, a disliked song of an artist you like only lowers its weight).
5. Scores are divided by `listeners ^ discovery`, which is what the slider controls.

The more days of data, the better the results: one day is roughly 16,000 listeners and 10,000 artists.

## Getting started

Requirements: **Python 3.14+** (the dumps use the standard library's zstd support) and **Node.js 22+** to build the interface.

```bash
git clone https://github.com/Daarunia/Tunearth.git
cd Tunearth
python -m venv .venv
.venv\Scripts\activate          # macOS / Linux: source .venv/bin/activate
pip install -e .

# Build the web interface once
cd web && npm install && npm run build && cd ..

# Fetch two weeks of listening data, then build the matrix (~1 min per day)
tunearth download --days 14
tunearth build

# Open the interface on http://127.0.0.1:8765
tunearth serve
```

Run `download` and `build` again later to add the newest days: dumps already processed are skipped. `build --no-tracks` skips the song matrix (faster, no *Songs* mode).

### Getting your Spotify export

On spotify.com, go to **Account → Privacy settings → Download your data** and request **Account data**. Spotify emails a link within a few days. Drop the `.zip` (or `YourLibrary.json` / `StreamingHistory*.json`) on the page. The *Extended streaming history* export works as well.

### Creating Spotify playlists (optional)

The *Songs* mode can turn its results into a private playlist on your Spotify account, play them in full on one of your Spotify devices (computer, phone, speaker, with its volume), and *Like* on a song also adds it to your Spotify Liked Songs. Playback needs the Spotify app open on that device. Spotify only allows this through an app of your own:

1. On [developer.spotify.com/dashboard](https://developer.spotify.com/dashboard), create an app (Spotify requires its owner to have **Premium**). Tick *Web API* and add the redirect URI `http://127.0.0.1:8765/callback`.
2. Paste its **Client ID** in Tunearth (Songs mode, above the results), then click *Connect Spotify*.

Tunearth uses the PKCE flow, so there is no client secret to keep; it only asks for the `playlist-modify-private`, `user-library-modify`, `user-modify-playback-state` and `user-read-playback-state` permissions (create private playlists, save songs, start playback and list your devices), never to read your library or history. The Client ID and your tokens are stored in `data/spotify.json`. Without an app, *Copy the list* gives an "Artist - Title" list that converters such as TuneMyMusic or Soundiiz can turn into a playlist.

## Command line

```bash
tunearth recommend --spotify my_spotify_data.zip --discovery 0.5
tunearth recommend --artists my_artists.txt --method als -n 50 --csv results.csv
tunearth recommend --artist Slowdive --artist "Cocteau Twins" --max-listeners 150
tunearth recommend --spotify my_spotify_data.zip --dislike Nickelback --avoid 1
```

| Option | Effect |
| --- | --- |
| `--spotify` | Spotify export: the `.zip`, its folder or a `.json` file |
| `--artists` | text file, one artist per line, optional weight: `Slowdive ; 3` |
| `--artist` | one artist, repeatable |
| `--dislike` | an artist to avoid, along with its neighbours, repeatable |
| `--avoid 0.5` | strength of dislikes: 0 = only hide rejected artists, 1 = strong |
| `--method cosine\|als` | recommendation engine (default `cosine`) |
| `--discovery 0.5` | penalizes popularity: 0 = none, 1 = strong |
| `--max-listeners 150` | hides artists with more listeners than that |
| `--min-listeners 10` | ignores artists with fewer listeners (noise, typos) |
| `--top 50` | how many of your artists make up the profile |
| `-n 30` | number of recommendations |
| `--csv file.csv` | also saves the results |
| `-v` | lists your artists missing from the data |

`tunearth serve` accepts `--port`, `--min-listeners` and `--no-browser`.

## Privacy

Recommendations are computed entirely on your machine, and the server only listens on `127.0.0.1`. To display the recommended artists, the interface sends **their names** (never your profile) to the public Deezer and MusicBrainz APIs; answers are cached in `data/cache/`. Searching for a song to dislike sends what you type to Deezer's search, and the *Songs* mode looks up each recommended song (artist and title) on Deezer for its cover and preview. Your artists, songs, dislikes and settings are saved in `data/profile.json` on your machine, so every browser you open the page in finds them; the server only answers requests addressed to `127.0.0.1` or `localhost`.

## Development

```bash
pip install -e ".[dev]"
pytest                          # engine, Spotify import and web API
ruff check tunearth tests && ruff format tunearth tests

cd web
npm run dev                     # hot reload on http://127.0.0.1:5173, proxies /api to `tunearth serve`
npm run format && npm run build # Prettier, vue-tsc and Vite
```

| Layer | Technologies |
| --- | --- |
| Engine | Python, NumPy, SciPy, implicit (ALS) |
| Server | Starlette, Uvicorn |
| Interface | Vue 3, TypeScript, Vite |
| Data | ListenBrainz dumps, Deezer API, MusicBrainz API |

## Credits

- Listening data: [ListenBrainz](https://listenbrainz.org) by the [MetaBrainz Foundation](https://metabrainz.org), released under CC0.
- Genres: [MusicBrainz](https://musicbrainz.org) community tags (CC BY-NC-SA 3.0).
- Photos and previews: [Deezer API](https://developers.deezer.com).

Tunearth is not affiliated with Spotify, Deezer or MetaBrainz.

## License

[Apache License 2.0](LICENSE)
