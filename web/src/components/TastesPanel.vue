<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import {
  importSpotify,
  sameTrack,
  searchArtists,
  searchTracks,
  type Dislikes,
  type LikedTrack,
  type Taste,
  type Track,
} from '../api'

const tastes = defineModel<Taste[]>('tastes', { required: true })
const dislikes = defineModel<Dislikes>('dislikes', { required: true })
const tracks = defineModel<LikedTrack[]>('tracks', { required: true })
defineProps<{ tracksMode: boolean }>()

/** Nombre d'artistes pris en compte par le serveur (paramètre « top »). */
const TOP = 50

const sorted = computed(() => [...tastes.value].sort((a, b) => b.weight - a.weight))
const showAll = ref(false)
const visible = computed(() => (showAll.value ? sorted.value : sorted.value.slice(0, TOP)))
const unknownCount = computed(() => tastes.value.filter((t) => t.known === false).length)
/** Les TOP artistes connus de plus fort poids : les seuls que le serveur utilise. */
const counted = computed(
  () =>
    new Set(
      sorted.value
        .filter((t) => t.known !== false)
        .slice(0, TOP)
        .map((t) => t.name),
    ),
)

// --- Import de l'export Spotify ---
const importing = ref(false)
const importError = ref('')
const dragging = ref(false)
const fileInput = ref<HTMLInputElement>()

async function importFile(file: File | undefined) {
  if (!file) return
  importing.value = true
  importError.value = ''
  try {
    const { tastes: imported, dislikes: refused, tracks: importedTracks } = await importSpotify(file)
    const byName = new Map(tastes.value.map((t) => [t.name.toLowerCase(), t]))
    for (const taste of imported) {
      const existing = byName.get(taste.name.toLowerCase())
      if (existing) existing.weight = Math.max(existing.weight, taste.weight)
      else byName.set(taste.name.toLowerCase(), taste)
    }
    tastes.value = [...byName.values()]
    const merged = [...tracks.value]
    for (const track of importedTracks) {
      const existing = merged.find((t) => sameTrack(t, track))
      if (existing) {
        existing.weight = Math.max(existing.weight, track.weight)
        existing.known = track.known
      } else merged.push(track)
    }
    tracks.value = merged
    for (const name of refused.artists) addDislikedArtist(name)
    for (const track of refused.tracks) addDislikedTrack(track)
  } catch (error) {
    importError.value = (error as Error).message
  } finally {
    importing.value = false
    if (fileInput.value) fileInput.value.value = ''
  }
}

function onDrop(event: DragEvent) {
  dragging.value = false
  void importFile(event.dataTransfer?.files[0])
}

// --- Titres aimés (mode Titres) ---
const sortedTracks = computed(() => [...tracks.value].sort((a, b) => b.weight - a.weight))
const showAllTracks = ref(false)
const visibleTracks = computed(() => (showAllTracks.value ? sortedTracks.value : sortedTracks.value.slice(0, TOP)))
const unknownTracks = computed(() => tracks.value.filter((t) => t.known === false).length)

function removeTrack(track: LikedTrack) {
  tracks.value = tracks.value.filter((t) => t !== track)
}

function clearTracks() {
  if (confirm('Retirer tous tes titres aimés ?')) tracks.value = []
}

// --- Ajout manuel, avec suggestions tirées de la matrice ---
const query = ref('')
const suggestions = ref<{ name: string; listeners: number }[]>([])
let searchTimer: ReturnType<typeof setTimeout> | undefined

watch(query, (q) => {
  clearTimeout(searchTimer)
  if (q.trim().length < 2) {
    suggestions.value = []
    return
  }
  searchTimer = setTimeout(async () => {
    try {
      suggestions.value = await searchArtists(q)
    } catch {
      suggestions.value = []
    }
  }, 200)
})

function add(name: string) {
  const existing = tastes.value.find((t) => t.name.toLowerCase() === name.toLowerCase())
  if (existing) existing.weight += 1
  else tastes.value = [...tastes.value, { name, weight: 3, known: true }]
  forgiveArtist(name)
  query.value = ''
  suggestions.value = []
}

function remove(taste: Taste) {
  tastes.value = tastes.value.filter((t) => t !== taste)
}

// --- Ce que tu n'aimes pas : artistes de la matrice, titres cherchés sur Deezer ---
const dislikeQuery = ref('')
const dislikeArtists = ref<{ name: string; listeners: number }[]>([])
const dislikeTracks = ref<Track[]>([])
const searchingTracks = ref(false)
let dislikeTimer: ReturnType<typeof setTimeout> | undefined
/** Numéro de la dernière recherche : une réponse Deezer en retard n'écrase pas la suivante. */
let dislikeSearch = 0

watch(dislikeQuery, (q) => {
  clearTimeout(dislikeTimer)
  const current = ++dislikeSearch
  if (q.trim().length < 2) {
    dislikeArtists.value = []
    dislikeTracks.value = []
    searchingTracks.value = false
    return
  }
  dislikeTimer = setTimeout(() => {
    searchArtists(q)
      .then((found) => current === dislikeSearch && (dislikeArtists.value = found.slice(0, 4)))
      .catch(() => {})
    searchingTracks.value = true
    searchTracks(q)
      .then((found) => current === dislikeSearch && (dislikeTracks.value = found))
      .catch(() => current === dislikeSearch && (dislikeTracks.value = []))
      .finally(() => current === dislikeSearch && (searchingTracks.value = false))
  }, 350)
})

const sameName = (a: string, b: string) => a.toLowerCase() === b.toLowerCase()

function addDislikedArtist(name: string) {
  if (dislikes.value.artists.some((n) => sameName(n, name))) return
  dislikes.value = { ...dislikes.value, artists: [...dislikes.value.artists, name] }
  // Un artiste rejeté n'a plus rien à faire dans tes goûts.
  tastes.value = tastes.value.filter((t) => !sameName(t.name, name))
}

function addDislikedTrack(track: Track) {
  if (dislikes.value.tracks.some((t) => sameTrack(t, track))) return
  dislikes.value = { ...dislikes.value, tracks: [...dislikes.value.tracks, track] }
}

function pickDislike(add: () => void) {
  add()
  dislikeQuery.value = ''
}

function forgiveArtist(name: string) {
  dislikes.value = { ...dislikes.value, artists: dislikes.value.artists.filter((n) => !sameName(n, name)) }
}

function forgiveTrack(track: Track) {
  dislikes.value = { ...dislikes.value, tracks: dislikes.value.tracks.filter((t) => t !== track) }
}

function clearAll() {
  if (confirm('Retirer tous tes artistes ?')) tastes.value = []
}
</script>

<template>
  <aside class="panel">
    <section>
      <h2>Tes goûts</h2>
      <div
        class="drop"
        :class="{ dragging }"
        @dragover.prevent="dragging = true"
        @dragleave="dragging = false"
        @drop.prevent="onDrop"
        @click="fileInput?.click()"
      >
        <input
          ref="fileInput"
          type="file"
          accept=".zip,.json"
          hidden
          @change="importFile(($event.target as HTMLInputElement).files?.[0])"
        />
        <strong>{{ importing ? 'Lecture…' : 'Dépose ton export Spotify' }}</strong>
        <span class="muted">le .zip, ou YourLibrary.json / StreamingHistory*.json</span>
      </div>
      <p v-if="importError" class="error small">{{ importError }}</p>
      <details class="small help">
        <summary>Comment obtenir l'export ?</summary>
        Sur spotify.com : Compte → Confidentialité → « Télécharger vos données », cocher « Données du compte ». Spotify
        envoie un lien par e-mail sous quelques jours.
      </details>
    </section>

    <section class="search">
      <input
        v-model="query"
        type="search"
        placeholder="Ajouter un artiste…"
        @keydown.enter="suggestions[0] && add(suggestions[0].name)"
      />
      <ul v-if="suggestions.length" class="suggestions">
        <li v-for="s in suggestions" :key="s.name">
          <button class="ghost" @click="add(s.name)">
            {{ s.name }} <span class="faint">· {{ s.listeners }} auditeurs</span>
          </button>
        </li>
      </ul>
    </section>

    <section v-if="tracksMode && tracks.length">
      <div class="list-head">
        <span class="muted small">
          {{ tracks.length }} titre{{ tracks.length > 1 ? 's' : '' }} aimé{{ tracks.length > 1 ? 's' : '' }}
          <template v-if="unknownTracks"> · {{ unknownTracks }} absents des données</template>
        </span>
        <button class="ghost small" @click="clearTracks">Tout retirer</button>
      </div>
      <ul class="refused-tracks small liked">
        <li
          v-for="track in visibleTracks"
          :key="`${track.artist}-${track.title}`"
          :class="{ unknown: track.known === false }"
        >
          <span
            class="name"
            :title="
              track.known === false ? 'Absent des données ListenBrainz : ignoré' : `${track.title} · ${track.artist}`
            "
            >{{ track.title }} <span class="faint">· {{ track.artist }}</span></span
          >
          <button class="ghost remove" :aria-label="`Retirer ${track.title}`" @click="removeTrack(track)">×</button>
        </li>
      </ul>
      <button v-if="sortedTracks.length > TOP" class="ghost small" @click="showAllTracks = !showAllTracks">
        {{ showAllTracks ? 'Réduire' : `Voir les ${sortedTracks.length - TOP} autres` }}
      </button>
    </section>

    <section v-if="tastes.length && !tracksMode">
      <div class="list-head">
        <span class="muted small">
          {{ tastes.length }} artiste{{ tastes.length > 1 ? 's' : '' }}
          <template v-if="unknownCount">
            · {{ unknownCount }} absent{{ unknownCount > 1 ? 's' : '' }} des données</template
          >
        </span>
        <button class="ghost small" @click="clearAll">Tout retirer</button>
      </div>
      <ul class="tastes">
        <li
          v-for="taste in visible"
          :key="taste.name"
          :class="{ unknown: taste.known === false, beyond: taste.known !== false && !counted.has(taste.name) }"
        >
          <span class="name" :title="taste.known === false ? 'Absent des données ListenBrainz : ignoré' : taste.name">{{
            taste.name
          }}</span>
          <input
            v-model.number="taste.weight"
            type="range"
            min="0.5"
            max="10"
            step="0.5"
            :aria-label="`Poids de ${taste.name}`"
          />
          <button class="ghost remove" :aria-label="`Retirer ${taste.name}`" @click="remove(taste)">×</button>
        </li>
      </ul>
      <button v-if="sorted.length > TOP" class="ghost small" @click="showAll = !showAll">
        {{ showAll ? 'Réduire' : `Voir les ${sorted.length - TOP} autres` }}
      </button>
    </section>

    <section>
      <h2>Je n'aime pas</h2>
      <div class="search">
        <input
          v-model="dislikeQuery"
          type="search"
          placeholder="Un artiste, ou « artiste titre »…"
          @keydown.enter="dislikeArtists[0] && pickDislike(() => addDislikedArtist(dislikeArtists[0]!.name))"
        />
        <div v-if="dislikeArtists.length || dislikeTracks.length || searchingTracks" class="suggestions inline">
          <template v-if="dislikeArtists.length">
            <p class="group faint">Tout l'artiste</p>
            <button
              v-for="a in dislikeArtists"
              :key="a.name"
              class="ghost"
              @click="pickDislike(() => addDislikedArtist(a.name))"
            >
              {{ a.name }}
            </button>
          </template>
          <p class="group faint">Un titre seulement</p>
          <button
            v-for="t in dislikeTracks"
            :key="`${t.artist}-${t.title}`"
            class="ghost"
            :disabled="t.known === false"
            :title="t.known === false ? `${t.artist} : absent des données ListenBrainz, refus sans effet` : undefined"
            @click="pickDislike(() => addDislikedTrack({ artist: t.artist, title: t.title }))"
          >
            {{ t.title }} <span class="faint">· {{ t.artist }}</span>
            <span v-if="t.known === false" class="faint"> (absent des données)</span>
          </button>
          <p v-if="searchingTracks" class="faint small pad">recherche sur Deezer…</p>
          <p v-else-if="!dislikeTracks.length" class="faint small pad">aucun titre trouvé</p>
        </div>
      </div>
      <p v-if="!dislikes.artists.length && !dislikes.tracks.length" class="faint small hint">
        Un artiste rejeté n'est plus proposé et ses voisins reculent. Un titre seul pèse un tiers d'artiste : l'artiste
        reste proposé.
      </p>
      <div v-if="dislikes.artists.length" class="chips">
        <button
          v-for="name in dislikes.artists"
          :key="name"
          class="ghost small"
          title="Retirer de tes refus"
          @click="forgiveArtist(name)"
        >
          {{ name }} ×
        </button>
      </div>
      <ul v-if="dislikes.tracks.length" class="refused-tracks small">
        <li v-for="track in dislikes.tracks" :key="`${track.artist}-${track.title}`">
          <span class="name"
            >{{ track.title }} <span class="faint">· {{ track.artist }}</span></span
          >
          <button class="ghost remove" title="Retirer de tes refus" @click="forgiveTrack(track)">×</button>
        </li>
      </ul>
    </section>
  </aside>
</template>

<style scoped>
.panel {
  display: flex;
  flex-direction: column;
  gap: 20px;
}

h2 {
  margin: 0 0 10px;
  font-size: 15px;
  letter-spacing: 0.04em;
  text-transform: uppercase;
  color: var(--muted);
}

h3 {
  margin: 0 0 8px;
  font-size: 13px;
  color: var(--muted);
}

.small {
  font-size: 13px;
}

.drop {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 18px;
  border: 1.5px dashed var(--border);
  border-radius: var(--radius);
  text-align: center;
  cursor: pointer;
  font-size: 13px;
  transition:
    border-color 0.15s,
    background 0.15s;
}

.drop:hover,
.drop.dragging {
  border-color: var(--accent);
  background: var(--accent-soft);
}

.drop strong {
  font-size: 14px;
}

.help {
  margin-top: 8px;
  color: var(--muted);
}

.help summary {
  cursor: pointer;
}

.search {
  position: relative;
}

.suggestions {
  position: absolute;
  z-index: 10;
  left: 0;
  right: 0;
  margin: 4px 0 0;
  padding: 4px;
  list-style: none;
  background: var(--surface-2);
  border: 1px solid var(--border);
  border-radius: 8px;
  box-shadow: 0 8px 24px rgba(0, 0, 0, 0.4);
}

.suggestions button {
  width: 100%;
  text-align: left;
  color: var(--text);
}

.list-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 6px;
}

.tastes {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.tastes li {
  display: grid;
  grid-template-columns: 1fr 90px 28px;
  align-items: center;
  gap: 8px;
  padding: 2px 0;
}

.tastes .name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 14px;
}

.tastes li.unknown .name,
.tastes li.beyond .name {
  color: var(--faint);
  text-decoration: line-through;
}

.remove {
  padding: 0 6px;
  font-size: 18px;
  line-height: 1;
}

.chips {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  margin-top: 8px;
}

/* Dans le panneau défilant, une liste flottante serait coupée : celle des refus prend sa place dans le flux. */
.suggestions.inline {
  position: static;
  box-shadow: none;
}

.suggestions button:disabled {
  opacity: 0.5;
  cursor: default;
}

.group {
  margin: 4px 8px 2px;
  font-size: 11px;
  text-transform: uppercase;
  letter-spacing: 0.04em;
}

.pad {
  margin: 4px 8px;
}

.hint {
  margin: 8px 0 0;
}

.refused-tracks {
  list-style: none;
  margin: 8px 0 0;
  padding: 0;
}

.refused-tracks li {
  display: grid;
  grid-template-columns: 1fr 28px;
  align-items: center;
  gap: 8px;
}

.liked li.unknown .name {
  color: var(--faint);
  text-decoration: line-through;
}

.refused-tracks .name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
</style>
