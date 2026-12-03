<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { importSpotify, searchArtists, type Taste } from '../api'

const tastes = defineModel<Taste[]>('tastes', { required: true })
const excluded = defineModel<string[]>('excluded', { required: true })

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
    const { tastes: imported } = await importSpotify(file)
    const byName = new Map(tastes.value.map((t) => [t.name.toLowerCase(), t]))
    for (const taste of imported) {
      const existing = byName.get(taste.name.toLowerCase())
      if (existing) existing.weight = Math.max(existing.weight, taste.weight)
      else byName.set(taste.name.toLowerCase(), taste)
    }
    tastes.value = [...byName.values()]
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
  query.value = ''
  suggestions.value = []
}

function remove(taste: Taste) {
  tastes.value = tastes.value.filter((t) => t !== taste)
}

function restore(name: string) {
  excluded.value = excluded.value.filter((n) => n !== name)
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

    <section v-if="tastes.length">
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

    <section v-if="excluded.length">
      <h3>Écartés</h3>
      <div class="excluded">
        <button
          v-for="name in excluded"
          :key="name"
          class="ghost small"
          title="Remettre dans les recommandations"
          @click="restore(name)"
        >
          {{ name }} ↺
        </button>
      </div>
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

.excluded {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}
</style>
