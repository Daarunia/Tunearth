/** Appels au serveur Python local (tunearth/web.py). */

export interface Status {
  ready: boolean
  message?: string
  users?: number
  artists?: number
  days?: number | null
}

export interface Taste {
  name: string
  weight: number
  /** false : absent de la matrice, donc sans effet sur les recommandations. */
  known?: boolean
}

export type Method = 'cosine' | 'als'

export interface Settings {
  method: Method
  discovery: number
  n: number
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

export const searchArtists = (q: string) =>
  request<{ name: string; listeners: number }[]>(`/api/artists?q=${encodeURIComponent(q)}`)

export const importSpotify = (file: File) =>
  request<{ tastes: Taste[] }>('/api/import/spotify', { method: 'POST', body: file })

export const recommend = (tastes: Taste[], exclude: string[], settings: Settings) =>
  request<RecommendResponse>('/api/recommend', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ tastes, exclude, ...settings }),
  })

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
