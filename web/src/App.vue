<script setup lang="ts">
import { onMounted, ref, watch } from 'vue'
import {
  getStatus,
  recommend,
  resetGenreQueue,
  type Recommendation,
  type Settings,
  type Status,
  type Taste,
} from './api'
import ResultCard from './components/ResultCard.vue'
import TastesPanel from './components/TastesPanel.vue'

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
const tastes = ref<Taste[]>(tastesFromUrl() ?? load('tastes', []))
const excluded = ref<string[]>(load('excluded', []))
const settings = ref<Settings>({ method: 'cosine', discovery: 0.3, n: 30, ...load('settings', {}) })

const results = ref<Recommendation[]>([])
const missing = ref<string[]>([])
const loading = ref(false)
const error = ref('')
/** Numéro de la dernière requête : les réponses plus anciennes sont ignorées. */
let generation = 0
/** Change à chaque liste affichée : les cartes repartent de zéro (genres et extraits redemandés). */
const listId = ref(0)

watch(tastes, (v) => save('tastes', v), { deep: true })
watch(excluded, (v) => save('excluded', v), { deep: true })
watch(settings, (v) => save('settings', v), { deep: true })

let timer: ReturnType<typeof setTimeout> | undefined
watch([tastes, excluded, settings], () => schedule(), { deep: true })

function schedule() {
  clearTimeout(timer)
  timer = setTimeout(refresh, 400)
}

async function refresh() {
  if (!status.value?.ready) return
  const usable = tastes.value.filter((t) => t.known !== false && t.weight > 0)
  if (!usable.length) {
    results.value = []
    error.value = ''
    return
  }
  const current = ++generation
  loading.value = true
  error.value = ''
  try {
    const response = await recommend(usable, excluded.value, settings.value)
    if (current !== generation) return
    resetGenreQueue()
    listId.value++
    results.value = response.results
    missing.value = response.missing
  } catch (e) {
    if (current === generation) error.value = (e as Error).message
  } finally {
    if (current === generation) loading.value = false
  }
}

function like(rec: Recommendation) {
  tastes.value = [...tastes.value, { name: rec.name, weight: 3, known: true }]
}

function dismiss(rec: Recommendation) {
  excluded.value = [...excluded.value, rec.name]
}

// --- Un seul extrait à la fois ---
const audio = new Audio()
/** Artiste dont l'extrait est en cours de lecture. */
const playing = ref<string | null>(null)
audio.addEventListener('ended', () => (playing.value = null))

function playFor(rec: Recommendation, url: string | null) {
  audio.pause()
  playing.value = url ? rec.name : null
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
  void refresh()
})

const discoveryLabel = (value: number) =>
  value < 0.15 ? 'Familier' : value < 0.45 ? 'Équilibré' : value < 0.8 ? 'Pointu' : 'Confidentiel'
</script>

<template>
  <header class="top">
    <div class="brand">
      <svg viewBox="0 0 32 32" width="26" height="26" aria-hidden="true">
        <circle cx="16" cy="16" r="15" fill="#2a221c" />
        <circle cx="16" cy="16" r="10.5" fill="none" stroke="#e8a33d" stroke-width="1.4" />
        <circle cx="16" cy="16" r="6.5" fill="none" stroke="#5a4a3d" stroke-width="1" />
        <circle cx="16" cy="16" r="2.6" fill="#e8a33d" />
      </svg>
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
    <TastesPanel v-model:tastes="tastes" v-model:excluded="excluded" class="sidebar" />

    <section class="content">
      <div class="controls">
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
      <p v-if="loading" class="muted small">
        Calcul…<template v-if="settings.method === 'als'">
          (le premier passage en mode Profond prend quelques secondes)</template
        >
      </p>

      <div v-if="!tastes.length" class="empty">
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

.count {
  display: flex;
  align-items: center;
  gap: 8px;
}

.count select {
  width: auto;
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
