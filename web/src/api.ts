/** Appels au serveur Python local (tunearth/web.py). */

export interface Status {
  ready: boolean
  message?: string
  users?: number
  artists?: number
  days?: number | null
  /** Matrice des titres construite : le mode Titres est disponible. */
  tracks?: boolean
}

export interface Taste {
  name: string
  weight: number
  /** false : absent de la matrice, donc sans effet sur les recommandations. */
  known?: boolean
}

export interface Track {
  artist: string
  title: string
  /**
   * false : absent de la matrice (recherche de refus : l'artiste ; titres aimés : le titre), donc sans effet.
   * null : matrice des titres pas encore construite.
   */
  known?: boolean | null
}

/** Ce que tu n'aimes pas : des artistes entiers, ou seulement certains titres (un titre pèse un tiers d'artiste). */
export interface Dislikes {
  artists: string[]
  tracks: Track[]
}

/** Titre aimé (mode Titres), avec son poids comme pour un artiste. */
export interface LikedTrack extends Track {
  weight: number
}

export type Method = 'cosine' | 'als'
export type Mode = 'artists' | 'tracks'

export interface Settings {
  method: Method
  discovery: number
  n: number
  /** Force des refus : 0 = seuls les artistes rejetés disparaissent, 2 = leurs voisins aussi, nettement. */
  avoid: number
  mode: Mode
  /** Mode Titres : seulement des artistes absents de tes goûts et de tes titres likés. */
  fresh: boolean
  /** Volume des extraits Deezer, de 0 à 1. */
  volume: number
}

export interface Recommendation {
  name: string
  score: number
  listeners: number
  because: string[]
}

export interface RecommendResponse {
  results: Recommendation[]
  profile: number
  missing: string[]
}

/** Titre recommandé : `name` est l'artiste, comme pour une recommandation d'artiste. */
export interface TrackRecommendation {
  name: string
  title: string
  score: number
  listeners: number
  because: Track[]
}

export interface TrackInfo {
  cover: string | null
  album: string | null
  deezer: string | null
  preview: string | null
}

export interface DeezerInfo {
  picture: string | null
  fans: number | null
  deezer: string | null
  preview: { title: string; url: string; link: string } | null
}

export interface MusicBrainzInfo {
  genres: string[]
  musicbrainz: string | null
  country: string | null
}

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, init)
  const body = await response.json().catch(() => ({}))
  if (!response.ok) {
    throw new Error(body.error ?? `Erreur ${response.status}`)
  }
  return body as T
}

export const getStatus = () => request<Status>('/api/status')

/** Profil gardé par le serveur (data/profile.json) : le même dans tous les navigateurs. */
export interface Profile {
  tastes?: Taste[]
  tracks?: LikedTrack[]
  dislikes?: Dislikes
  settings?: Partial<Settings>
}

export const getProfile = () => request<Profile>('/api/profile')

export const saveProfile = (profile: Profile) =>
  request<{ saved: boolean }>('/api/profile', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(profile),
  })

export const searchArtists = (q: string) =>
  request<{ name: string; listeners: number }[]>(`/api/artists?q=${encodeURIComponent(q)}`)

/** Titres Deezer correspondant à une recherche libre (« artiste titre »). */
export const searchTracks = (q: string) => request<Track[]>(`/api/tracks?q=${encodeURIComponent(q)}`)

export const importSpotify = (file: File) =>
  request<{ tastes: Taste[]; dislikes: Dislikes; tracks: LikedTrack[] }>('/api/import/spotify', {
    method: 'POST',
    body: file,
  })

export const recommend = (tastes: Taste[], dislikes: Dislikes, settings: Settings) =>
  request<RecommendResponse>('/api/recommend', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ tastes, dislikes, ...settings }),
  })

export const recommendTracks = (tracks: LikedTrack[], tastes: Taste[], dislikes: Dislikes, settings: Settings) =>
  request<{ results: TrackRecommendation[]; profile: number; missing: string[] }>('/api/recommend', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ tracks, tastes, dislikes, ...settings }),
  })

export const trackInfo = (track: Track) =>
  request<TrackInfo>(
    `/api/track-info?artist=${encodeURIComponent(track.artist)}&title=${encodeURIComponent(track.title)}`,
  )

// --- Spotify : connexion à ton compte pour y créer des playlists ---
export interface SpotifyStatus {
  configured: boolean
  connected: boolean
  /** Connexion avec la permission de liker (une connexion plus ancienne doit être refaite). */
  can_like: boolean
  /** Connexion avec la permission de lancer la lecture sur tes appareils. */
  can_play: boolean
}

/** Appareil Spotify ouvert (PC, téléphone, enceinte…). */
export interface SpotifyDevice {
  id: string
  name: string
  type: string
  active: boolean
  volume: number | null
  supports_volume: boolean
}

export const spotifyDevices = () => request<SpotifyDevice[]>('/api/spotify/devices')

export const playOnSpotify = (tracks: Track[], deviceId: string) =>
  request<{ played: number; missing: Track[] }>('/api/spotify/play', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      tracks: tracks.map(({ artist, title }) => ({ artist, title })),
      device_id: deviceId || null,
    }),
  })

export const setSpotifyVolume = (percent: number, deviceId: string) =>
  request<{ volume: number }>('/api/spotify/volume', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ percent, device_id: deviceId || null }),
  })

/** Résultat d'un like envoyé à Spotify. */
export type SpotifyLike = 'pending' | 'liked' | 'not_found' | 'not_allowed' | 'error'

export const likeOnSpotify = (track: Track) =>
  request<{ liked: boolean; reason: 'not_allowed' | 'not_found' | null }>('/api/spotify/like', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ artist: track.artist, title: track.title }),
  })

export const spotifyStatus = () => request<SpotifyStatus>('/api/spotify')

export const setSpotifyClientId = (clientId: string) =>
  request<SpotifyStatus>('/api/spotify', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ client_id: clientId }),
  })

export const disconnectSpotify = () => request<SpotifyStatus>('/api/spotify', { method: 'DELETE' })

export const createSpotifyPlaylist = (name: string, tracks: Track[]) =>
  request<{ url: string | null; added: number; missing: Track[] }>('/api/spotify/playlist', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name, tracks: tracks.map(({ artist, title }) => ({ artist, title })) }),
  })

/** Même artiste, même titre, à la casse près. */
export const sameTrack = (a: Track, b: Track) =>
  a.artist.toLowerCase() === b.artist.toLowerCase() && a.title.toLowerCase() === b.title.toLowerCase()

const info = <T>(name: string, source: string) =>
  request<T>(`/api/artist-info?source=${source}&name=${encodeURIComponent(name)}`)

export const deezerInfo = (name: string) => info<DeezerInfo>(name, 'deezer')

/**
 * Genres MusicBrainz, demandés un par un : le serveur est limité à une requête par seconde.
 * `resetGenreQueue` abandonne les demandes en attente quand la liste de résultats change.
 */
let queue: { name: string; resolve: (info: MusicBrainzInfo | null) => void }[] = []
let running = false

export function musicBrainzInfo(name: string): Promise<MusicBrainzInfo | null> {
  return new Promise((resolve) => {
    queue.push({ name, resolve })
    void drain()
  })
}

export function resetGenreQueue() {
  for (const item of queue) item.resolve(null)
  queue = []
}

async function drain() {
  if (running) return
  running = true
  while (queue.length) {
    const item = queue.shift()!
    try {
      item.resolve(await info<MusicBrainzInfo>(item.name, 'musicbrainz'))
    } catch {
      item.resolve(null)
    }
  }
  running = false
}
