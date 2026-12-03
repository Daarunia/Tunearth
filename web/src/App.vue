<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import {
  getProfile,
  getStatus,
  likeOnSpotify,
  playOnSpotify,
  spotifyStatus,
  saveProfile,
  recommend,
  recommendTracks,
  resetGenreQueue,
  sameTrack,
  type Dislikes,
  type LikedTrack,
  type Profile,
  type Recommendation,
  type Settings,
  type SpotifyLike,
  type SpotifyStatus,
  type Status,
  type Taste,
  type Track,
  type TrackRecommendation,
} from './api'
import PlaylistExport from './components/PlaylistExport.vue'
import ResultCard from './components/ResultCard.vue'
import TastesPanel from './components/TastesPanel.vue'
import TrackCard from './components/TrackCard.vue'

/** Lecture et écriture locales : le stockage peut être indisponible (navigation privée…). */
function load<T>(key: string, fallback: T): T {
  try {
    const raw = localStorage.getItem(`tunearth.${key}`)
    return raw ? (JSON.parse(raw) as T) : fallback
  } catch {
    return fallback
  }
}

function save(key: string, value: unknown) {
  try {
    localStorage.setItem(`tunearth.${key}`, JSON.stringify(value))
  } catch {
    /* pas de stockage : l'état reste pour cette session */
  }
}

/**
 * Un lien `?artists=Slowdive,Ride` remplace les goûts par ces artistes : pratique pour partager une sélection.
 * Le paramètre est retiré de l'adresse aussitôt, pour qu'un rechargement garde les modifications faites ensuite.
 */
function tastesFromUrl(): Taste[] | null {
  const params = new URLSearchParams(location.search)
  const names = params
    .get('artists')
    ?.split(',')
    .map((name) => name.trim())
    .filter(Boolean)
  if (!names?.length) return null
  params.delete('artists')
  const query = params.toString()
  history.replaceState(null, '', location.pathname + (query ? `?${query}` : ''))
  return names.map((name) => ({ name, weight: 3 }))
}

const status = ref<Status | null>(null)
const fromUrl = tastesFromUrl()
const tastes = ref<Taste[]>(fromUrl ?? load('tastes', []))
const dislikes = ref<Dislikes>(loadDislikes())
const likedTracks = ref<LikedTrack[]>(load('tracks', []))
const settings = ref<Settings>({
  method: 'cosine',
  discovery: 0.3,
  n: 30,
  avoid: 0.5,
  volume: 0.8,
  mode: 'artists',
  fresh: true,
  ...load('settings', {}),
})

/** Refus enregistrés ; les « écartés » des versions précédentes deviennent des artistes rejetés. */
function loadDislikes(): Dislikes {
  const stored = load<Dislikes>('dislikes', { artists: [], tracks: [] })
  const legacy = load<string[]>('excluded', [])
  if (legacy.length) {
    stored.artists = [...new Set([...stored.artists, ...legacy])]
    try {
      localStorage.removeItem('tunearth.excluded')
    } catch {
      /* rien à nettoyer */
    }
  }
  return stored
}

const results = ref<Recommendation[]>([])
const trackResults = ref<TrackRecommendation[]>([])
const tracksMode = computed(() => settings.value.mode === 'tracks' && !!status.value?.tracks)
const missing = ref<string[]>([])
const loading = ref(false)
const error = ref('')
/** Numéro de la dernière requête : les réponses plus anciennes sont ignorées. */
let generation = 0
/** Change à chaque liste affichée : les cartes repartent de zéro (genres et extraits redemandés). */
const listId = ref(0)

// immediate : des goûts venus d'un lien ?artists= sont enregistrés tout de suite, le paramètre étant retiré.
watch(tastes, (v) => save('tastes', v), { deep: true, immediate: true })
watch(dislikes, (v) => save('dislikes', v), { deep: true })
watch(likedTracks, (v) => save('tracks', v), { deep: true })
watch(settings, (v) => save('settings', v), { deep: true })

let timer: ReturnType<typeof setTimeout> | undefined
watch([tastes, dislikes, likedTracks, settings], () => schedule(), { deep: true })

// --- Profil gardé par le serveur ---
// Le stockage du navigateur ne suit pas d'un navigateur à l'autre (ni de 127.0.0.1 à localhost) : le serveur
// garde la référence dans data/profile.json, le navigateur n'en est qu'une copie.
/** Profil du serveur lu : avant, un enregistrement écraserait ce qu'il contient. */
let profileLoaded = false
let saveTimer: ReturnType<typeof setTimeout> | undefined

const snapshot = (): Profile => ({
  tastes: tastes.value,
  tracks: likedTracks.value,
  dislikes: dislikes.value,
  settings: settings.value,
})

watch(
  [tastes, dislikes, likedTracks, settings],
  () => {
    if (!profileLoaded) return
    clearTimeout(saveTimer)
    saveTimer = setTimeout(() => saveProfile(snapshot()).catch(() => {}), 600)
  },
  { deep: true },
)

/** Reprend le profil du serveur ; s'il est vide, y envoie celui de ce navigateur (première fois). */
async function loadProfile() {
  try {
    const remote = await getProfile()
    const empty = !remote.tastes?.length && !remote.tracks?.length
    if (empty) {
      await saveProfile(snapshot())
    } else {
      if (!fromUrl) tastes.value = remote.tastes ?? []
      likedTracks.value = remote.tracks ?? []
      dislikes.value = { artists: [], tracks: [], ...remote.dislikes }
      settings.value = { ...settings.value, ...remote.settings }
    }
  } catch {
    /* serveur ancien ou injoignable : on garde la copie du navigateur */
  }
  profileLoaded = true
}

function schedule() {
  clearTimeout(timer)
  timer = setTimeout(refresh, 400)
}

async function refresh() {
  if (!status.value?.ready) return
  const usable = tastes.value.filter((t) => t.known !== false && t.weight > 0)
  const usableTracks = likedTracks.value.filter((t) => t.known !== false && t.weight > 0)
  if (tracksMode.value ? !usableTracks.length : !usable.length) {
    results.value = []
    trackResults.value = []
    error.value = ''
    return
  }
  const current = ++generation
  loading.value = true
  error.value = ''
  try {
    if (tracksMode.value) {
      const response = await recommendTracks(usableTracks, tastes.value, dislikes.value, settings.value)
      if (current !== generation) return
      listId.value++
      trackResults.value = response.results
      missing.value = response.missing
    } else {
      const response = await recommend(usable, dislikes.value, settings.value)
      if (current !== generation) return
      resetGenreQueue()
      listId.value++
      results.value = response.results
      missing.value = response.missing
    }
  } catch (e) {
    if (current === generation) error.value = (e as Error).message
  } finally {
    if (current === generation) loading.value = false
  }
}

const sameName = (a: string, b: string) => a.toLowerCase() === b.toLowerCase()

/** Aimer un artiste lève ses refus : l'artiste entier comme ses titres. */
function like(rec: Recommendation) {
  tastes.value = [...tastes.value, { name: rec.name, weight: 3, known: true }]
  dislikes.value = {
    artists: dislikes.value.artists.filter((name) => !sameName(name, rec.name)),
    tracks: dislikes.value.tracks.filter((track) => !sameName(track.artist, rec.name)),
  }
}

function dismiss(rec: { name: string }) {
  if (dislikes.value.artists.some((name) => sameName(name, rec.name))) return
  dislikes.value = { ...dislikes.value, artists: [...dislikes.value.artists, rec.name] }
}

/** Un titre seul : l'artiste reste proposé, mais lui et ses voisins perdent un peu de terrain. */
function dislikeTrack(rec: { name: string }, title: string) {
  const track = { artist: rec.name, title }
  if (dislikes.value.tracks.some((t) => sameTrack(t, track))) return
  dislikes.value = { ...dislikes.value, tracks: [...dislikes.value.tracks, track] }
}

// --- Mode Titres ---
const trackId = (t: Track) => `${t.artist}\u241f${t.title}`

/** Like Spotify de chaque titre aimé depuis une carte, par titre (« artiste␟titre »). */
const spotifyLikes = ref<Record<string, SpotifyLike>>({})

async function likeTrack(rec: TrackRecommendation) {
  const track = { artist: rec.name, title: rec.title }
  if (!likedTracks.value.some((t) => sameTrack(t, track))) {
    likedTracks.value = [...likedTracks.value, { ...track, weight: 3, known: true }]
  }
  dislikes.value = { ...dislikes.value, tracks: dislikes.value.tracks.filter((t) => !sameTrack(t, track)) }

  // Le même titre liké aussi sur Spotify, si le compte est connecté avec cette permission.
  const id = trackId(track)
  if (spotifyLikes.value[id] === 'pending' || spotifyLikes.value[id] === 'liked') return
  spotifyLikes.value[id] = 'pending'
  try {
    const { liked, reason } = await likeOnSpotify(track)
    spotifyLikes.value[id] = liked ? 'liked' : (reason ?? 'error')
  } catch {
    spotifyLikes.value[id] = 'error'
  }
}

function dislikeRecommendedTrack(rec: TrackRecommendation) {
  dislikeTrack(rec, rec.title)
}

// --- Un seul extrait à la fois ---
const audio = new Audio()
/** Artiste (ou titre, en mode Titres) dont l'extrait est en cours de lecture. */
const playing = ref<string | null>(null)
audio.addEventListener('ended', () => (playing.value = null))
watch(
  () => settings.value.volume,
  (volume) => (audio.volume = Math.min(Math.max(volume, 0), 1)),
  { immediate: true },
)

function stopPreview() {
  audio.pause()
  playing.value = null
}

// --- Lecture sur Spotify (application ouverte sur un de tes appareils) ---
const spotify = ref<SpotifyStatus | null>(null)
/** Appareil choisi ; vide = l'appareil actif. Propre à ce navigateur. */
const spotifyDevice = ref<string>(load('spotifyDevice', ''))
watch(spotifyDevice, (v) => save('spotifyDevice', v))
const notice = ref('')

async function playTrackOnSpotify(rec: TrackRecommendation) {
  stopPreview()
  notice.value = `Lancement de « ${rec.title} » sur Spotify…`
  error.value = ''
  try {
    const { played } = await playOnSpotify([{ artist: rec.name, title: rec.title }], spotifyDevice.value)
    notice.value = played ? `En lecture sur Spotify : « ${rec.title} » (${rec.name}).` : ''
  } catch (e) {
    notice.value = ''
    error.value = (e as Error).message
  }
}

function playFor(rec: { name: string }, url: string | null, id = rec.name) {
  audio.pause()
  playing.value = url ? id : null
  if (url) {
    audio.src = url
    audio.play().catch(() => (playing.value = null))
  }
}

onMounted(async () => {
  try {
    status.value = await getStatus()
  } catch {
    status.value = { ready: false, message: 'Serveur injoignable : lance « tunearth serve ».' }
  }
  spotifyStatus()
    .then((s) => (spotify.value = s))
    .catch(() => (spotify.value = null))
  await loadProfile()
  void refresh()
})

const discoveryLabel = (value: number) =>
  value < 0.15 ? 'Familier' : value < 0.45 ? 'Équilibré' : value < 0.8 ? 'Pointu' : 'Confidentiel'

const avoidLabel = (value: number) =>
  value < 0.05 ? 'Rejetés seulement' : value < 0.4 ? 'Léger' : value < 1 ? 'Modéré' : value < 1.5 ? 'Fort' : 'Radical'

const hasDislikes = () => dislikes.value.artists.length + dislikes.value.tracks.length > 0
</script>

<template>
  <header class="top">
    <div class="brand">
      <img src="/logo.svg" width="30" height="30" alt="" />
      <h1>Tunearth</h1>
    </div>
    <p v-if="status?.ready" class="faint small">
      {{ status.users?.toLocaleString('fr-FR') }} auditeurs · {{ status.artists?.toLocaleString('fr-FR') }} artistes
      <template v-if="status.days">
        · {{ status.days }} jour{{ status.days > 1 ? 's' : '' }} de données ListenBrainz</template
      >
    </p>
  </header>

  <div v-if="status && !status.ready" class="notice">
    <strong>Pas encore de données.</strong>
    <p>{{ status.message }}</p>
  </div>

  <main v-else class="layout">
    <TastesPanel
      v-model:tastes="tastes"
      v-model:dislikes="dislikes"
      v-model:tracks="likedTracks"
      :tracks-mode="tracksMode"
      class="sidebar"
    />

    <section class="content">
      <div class="controls">
        <div class="segmented" role="radiogroup" aria-label="Recommander">
          <button
            :class="{ active: !tracksMode }"
            role="radio"
            :aria-checked="!tracksMode"
            @click="settings.mode = 'artists'"
          >
            Artistes
          </button>
          <button
            :class="{ active: tracksMode }"
            role="radio"
            :aria-checked="tracksMode"
            :disabled="!status?.tracks"
            :title="
              status?.tracks
                ? 'Des titres, d\'après tes titres likés'
                : 'Relance « tunearth build » pour le mode Titres'
            "
            @click="settings.mode = 'tracks'"
          >
            Titres
          </button>
        </div>

        <div class="segmented" role="radiogroup" aria-label="Méthode">
          <button
            :class="{ active: settings.method === 'cosine' }"
            role="radio"
            :aria-checked="settings.method === 'cosine'"
            title="Similarité entre artistes d'après leurs auditeurs communs"
            @click="settings.method = 'cosine'"
          >
            Voisins
          </button>
          <button
            :class="{ active: settings.method === 'als' }"
            role="radio"
            :aria-checked="settings.method === 'als'"
            title="Factorisation de la matrice : plus large, parfois plus fin sur les niches"
            @click="settings.method = 'als'"
          >
            Profond
          </button>
        </div>

        <label class="discovery">
          <span class="small">
            <span class="muted">Découverte</span> <strong>{{ discoveryLabel(settings.discovery) }}</strong>
          </span>
          <input v-model.number="settings.discovery" type="range" min="0" max="1" step="0.05" />
        </label>

        <label
          class="discovery"
          :class="{ inactive: !hasDislikes() }"
          title="À quel point éloigner ce qui ressemble à tes refus (sans refus, aucun effet)"
        >
          <span class="small">
            <span class="muted">Éviter</span> <strong>{{ avoidLabel(settings.avoid) }}</strong>
          </span>
          <input v-model.number="settings.avoid" type="range" min="0" max="2" step="0.1" />
        </label>

        <label v-if="tracksMode" class="count small" title="Écarte les artistes de tes goûts et de tes titres likés">
          <input v-model="settings.fresh" type="checkbox" />
          <span class="muted">Artistes nouveaux seulement</span>
        </label>

        <label class="count small" title="Volume des extraits de 30 s">
          <span class="muted" aria-hidden="true">🔊</span>
          <input
            v-model.number="settings.volume"
            class="preview-volume"
            type="range"
            min="0"
            max="1"
            step="0.05"
            aria-label="Volume des extraits"
          />
        </label>

        <label class="count small">
          <span class="muted">Résultats</span>
          <select v-model.number="settings.n">
            <option :value="20">20</option>
            <option :value="30">30</option>
            <option :value="50">50</option>
            <option :value="100">100</option>
          </select>
        </label>
      </div>

      <p v-if="error" class="error">{{ error }}</p>
      <p v-else-if="notice" class="muted small">{{ notice }}</p>
      <p v-if="loading" class="muted small">
        Calcul…<template v-if="settings.method === 'als'">
          (le premier passage en mode Profond prend quelques secondes)</template
        >
      </p>

      <PlaylistExport
        v-if="tracksMode && trackResults.length"
        v-model:spotify="spotify"
        v-model:device="spotifyDevice"
        :tracks="trackResults"
        @playing="stopPreview"
      />

      <div v-if="tracksMode && !likedTracks.length" class="empty">
        <h2>Le mode Titres part de tes titres likés</h2>
        <p class="muted">
          Dépose ton export Spotify à gauche (YourLibrary.json suffit) : les titres que tu as likés servent de point de
          départ, et Tunearth cherche ceux qu'écoutent les mêmes gens.
        </p>
      </div>

      <div v-else-if="tracksMode" class="grid" :class="{ stale: loading }">
        <TrackCard
          v-for="(rec, index) in trackResults"
          :key="`${listId}-${trackId({ artist: rec.name, title: rec.title })}`"
          :rec="rec"
          :rank="index + 1"
          :playing="playing === trackId({ artist: rec.name, title: rec.title })"
          :spotify-like="spotifyLikes[trackId({ artist: rec.name, title: rec.title })]"
          :can-play-spotify="!!spotify?.can_play"
          @like="likeTrack(rec)"
          @play-spotify="playTrackOnSpotify(rec)"
          @dislike-track="dislikeRecommendedTrack(rec)"
          @dislike-artist="dismiss(rec)"
          @play="(url) => playFor(rec, url, trackId({ artist: rec.name, title: rec.title }))"
        />
      </div>

      <div v-else-if="!tastes.length" class="empty">
        <h2>Par où commencer ?</h2>
        <p class="muted">
          Dépose ton export Spotify à gauche, ou ajoute quelques artistes que tu aimes. Les recommandations apparaissent
          ici, avec un extrait à écouter et ce qui les relie à tes goûts.
        </p>
      </div>

      <div v-else class="grid" :class="{ stale: loading }">
        <ResultCard
          v-for="(rec, index) in results"
          :key="`${listId}-${rec.name}`"
          :rec="rec"
          :rank="index + 1"
          :playing="playing === rec.name"
          @like="like(rec)"
          @dismiss="dismiss(rec)"
          @dislike-track="(title) => dislikeTrack(rec, title)"
          @play="(url) => playFor(rec, url)"
        />
      </div>
    </section>
  </main>
</template>

<style scoped>
.top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px 16px;
  padding: 14px 24px;
  border-bottom: 1px solid var(--border);
}

.brand {
  display: flex;
  align-items: center;
  gap: 10px;
}

h1 {
  margin: 0;
  font-size: 20px;
  letter-spacing: 0.02em;
}

.small {
  font-size: 13px;
  margin: 0;
}

.layout {
  display: grid;
  grid-template-columns: 320px 1fr;
  gap: 28px;
  padding: 20px 24px 40px;
  max-width: 1500px;
  margin: 0 auto;
}

.sidebar {
  position: sticky;
  top: 20px;
  align-self: start;
  max-height: calc(100vh - 40px);
  overflow-y: auto;
  padding-right: 4px;
}

.controls {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 14px 24px;
  margin-bottom: 18px;
}

.segmented {
  display: inline-flex;
  border: 1px solid var(--border);
  border-radius: 8px;
  overflow: hidden;
}

.segmented button {
  border: none;
  border-radius: 0;
  background: transparent;
  color: var(--muted);
  padding: 7px 16px;
}

.segmented button.active {
  background: var(--accent-soft);
  color: var(--accent);
}

.discovery {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 220px;
  flex: 0 1 280px;
}

.discovery.inactive {
  opacity: 0.5;
}

.count {
  display: flex;
  align-items: center;
  gap: 8px;
}

.count select {
  width: auto;
}

.preview-volume {
  width: 100px;
}

.count input[type='checkbox'] {
  width: auto;
  accent-color: var(--accent);
}

.segmented button:disabled {
  opacity: 0.4;
  cursor: not-allowed;
}

.grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(210px, 1fr));
  gap: 16px;
  transition: opacity 0.2s;
}

.grid.stale {
  opacity: 0.55;
}

.empty {
  padding: 48px 24px;
  text-align: center;
  border: 1px dashed var(--border);
  border-radius: var(--radius);
}

.empty h2 {
  margin: 0 0 8px;
}

.empty p {
  max-width: 460px;
  margin: 0 auto;
}

.notice {
  max-width: 560px;
  margin: 60px auto;
  padding: 24px;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius);
}

@media (max-width: 860px) {
  .layout {
    grid-template-columns: 1fr;
    padding: 16px;
  }

  .sidebar {
    position: static;
    max-height: none;
  }

  .top {
    padding: 12px 16px;
  }
}
</style>
