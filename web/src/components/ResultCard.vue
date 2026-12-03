<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { deezerInfo, musicBrainzInfo, type DeezerInfo, type MusicBrainzInfo, type Recommendation } from '../api'

const props = defineProps<{ rec: Recommendation; rank: number; playing: boolean }>()
const emit = defineEmits<{ like: []; dismiss: []; play: [url: string | null]; dislikeTrack: [title: string] }>()

const deezer = ref<DeezerInfo | null>(null)
const mb = ref<MusicBrainzInfo | null>(null)
const genresLoading = ref(true)
/** Titre de l'extrait déjà refusé depuis cette carte. */
const trackDisliked = ref(false)

function dislikeTrack(title: string) {
  trackDisliked.value = true
  if (props.playing) emit('play', null)
  emit('dislikeTrack', title)
}

onMounted(async () => {
  deezerInfo(props.rec.name)
    .then((info) => (deezer.value = info))
    .catch(() => {})
  mb.value = await musicBrainzInfo(props.rec.name)
  genresLoading.value = false
})

const spotifySearch = computed(() => `https://open.spotify.com/search/${encodeURIComponent(props.rec.name)}`)
const initials = computed(() =>
  props.rec.name
    .split(/\s+/)
    .slice(0, 2)
    .map((w) => w[0])
    .join('')
    .toUpperCase(),
)
const fans = computed(() => {
  const n = deezer.value?.fans
  if (n == null) return null
  return n >= 1000 ? `${Math.round(n / 1000)} k fans Deezer` : `${n} fans Deezer`
})
</script>

<template>
  <article class="card">
    <div class="cover">
      <img v-if="deezer?.picture" :src="deezer.picture" :alt="rec.name" loading="lazy" />
      <span v-else class="initials">{{ initials }}</span>
      <button
        v-if="deezer?.preview"
        class="play"
        :class="{ playing }"
        :aria-label="playing ? 'Arrêter l\'extrait' : `Écouter ${deezer.preview.title}`"
        :title="deezer.preview.title"
        @click="emit('play', playing ? null : deezer.preview.url)"
      >
        {{ playing ? '❚❚' : '▶' }}
      </button>
      <span class="rank">{{ rank }}</span>
    </div>

    <div class="body">
      <h3 :title="rec.name">{{ rec.name }}</h3>
      <p class="stats faint">
        {{ rec.listeners }} auditeurs ListenBrainz<template v-if="fans"> · {{ fans }}</template>
        <template v-if="mb?.country"> · {{ mb.country }}</template>
      </p>
      <p v-if="deezer?.preview" class="track small">
        <span class="faint">Extrait :</span>
        <span class="title" :title="deezer.preview.title">{{ deezer.preview.title }}</span>
        <button
          v-if="!trackDisliked"
          class="ghost tiny"
          title="Je n'aime pas ce titre : l'artiste reste proposé, mais ce qui lui ressemble recule un peu"
          @click="dislikeTrack(deezer.preview.title)"
        >
          Pas ce titre
        </button>
        <span v-else class="faint">· noté</span>
      </p>
      <div class="genres">
        <span v-for="genre in mb?.genres" :key="genre" class="chip">{{ genre }}</span>
        <span v-if="genresLoading" class="faint small">genres…</span>
      </div>
      <p v-if="rec.because.length" class="because muted">
        parce que tu écoutes <strong>{{ rec.because.join(', ') }}</strong>
      </p>
      <div class="links small">
        <a v-if="deezer?.deezer" :href="deezer.deezer" target="_blank" rel="noopener">Deezer</a>
        <a :href="spotifySearch" target="_blank" rel="noopener">Spotify</a>
        <a v-if="mb?.musicbrainz" :href="mb.musicbrainz" target="_blank" rel="noopener">MusicBrainz</a>
      </div>
    </div>

    <div class="actions">
      <button class="small" title="Ajouter à tes goûts" @click="emit('like')">♥ J'aime</button>
      <button class="ghost small" title="Ne plus le proposer" @click="emit('dismiss')">Pas pour moi</button>
    </div>
  </article>
</template>

<style scoped>
.card {
  display: flex;
  flex-direction: column;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  overflow: hidden;
}

.cover {
  position: relative;
  aspect-ratio: 1;
  background: linear-gradient(135deg, #2c241e, #1a1512);
  display: grid;
  place-items: center;
}

.cover img {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.initials {
  font-size: 40px;
  font-weight: 700;
  color: var(--faint);
  letter-spacing: 0.05em;
}

.rank {
  position: absolute;
  top: 8px;
  left: 8px;
  min-width: 26px;
  padding: 2px 7px;
  border-radius: 999px;
  background: rgba(20, 17, 15, 0.8);
  font-size: 12px;
  font-weight: 600;
  text-align: center;
}

.play {
  position: absolute;
  right: 10px;
  bottom: 10px;
  width: 42px;
  height: 42px;
  padding: 0;
  border-radius: 50%;
  border: none;
  background: var(--accent);
  color: #1a1209;
  font-size: 15px;
  box-shadow: 0 4px 14px rgba(0, 0, 0, 0.45);
}

.play.playing {
  background: var(--text);
}

.body {
  flex: 1;
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 12px 14px 6px;
}

h3 {
  margin: 0;
  font-size: 16px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.stats {
  margin: 0;
  font-size: 12px;
}

.track {
  display: flex;
  align-items: baseline;
  gap: 6px;
  margin: 0;
  min-width: 0;
}

.track .title {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-style: italic;
}

.tiny {
  flex: none;
  padding: 1px 6px;
  font-size: 11px;
}

.genres {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  min-height: 22px;
}

.because {
  margin: 0;
  font-size: 13px;
}

.because strong {
  color: var(--text);
  font-weight: 500;
}

.links {
  display: flex;
  gap: 12px;
  margin-top: auto;
}

.small {
  font-size: 12px;
}

.actions {
  display: flex;
  justify-content: space-between;
  padding: 8px 14px 12px;
}
</style>
