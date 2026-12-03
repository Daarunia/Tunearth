<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { trackInfo, type SpotifyLike, type TrackInfo, type TrackRecommendation } from '../api'

const props = defineProps<{
  rec: TrackRecommendation
  rank: number
  playing: boolean
  spotifyLike?: SpotifyLike
  /** Compte Spotify connecté avec la lecture : bouton pour jouer le morceau entier. */
  canPlaySpotify?: boolean
}>()

/** Ce que le like est devenu sur Spotify ; rien si le compte n'est pas connecté avec cette permission. */
const SPOTIFY_LIKE_TEXT: Partial<Record<SpotifyLike, string>> = {
  pending: 'Like sur Spotify…',
  liked: '♥ Liké aussi sur Spotify',
  not_found: 'Introuvable sur Spotify : liké dans Tunearth seulement',
  error: 'Like Spotify impossible : réessaie plus tard',
}
const emit = defineEmits<{
  like: []
  dislikeTrack: []
  dislikeArtist: []
  play: [url: string | null]
  playSpotify: []
}>()

const info = ref<TrackInfo | null>(null)
/** Recherche Deezer terminée : sans pochette ni extrait, on n'affiche plus « recherche… ». */
const loaded = ref(false)

onMounted(async () => {
  try {
    info.value = await trackInfo({ artist: props.rec.name, title: props.rec.title })
  } catch {
    info.value = null
  } finally {
    loaded.value = true
  }
})

const spotifySearch = computed(
  () => `https://open.spotify.com/search/${encodeURIComponent(`${props.rec.title} ${props.rec.name}`)}`,
)
const because = computed(() => props.rec.because.map((t) => `${t.title} (${t.artist})`).join(', '))
</script>

<template>
  <article class="card">
    <div class="cover">
      <img v-if="info?.cover" :src="info.cover" :alt="info.album ?? rec.title" loading="lazy" />
      <span v-else class="placeholder">♪</span>
      <button
        v-if="info?.preview"
        class="play"
        :class="{ playing }"
        :aria-label="playing ? 'Arrêter l\'extrait' : `Écouter ${rec.title}`"
        @click="emit('play', playing ? null : info.preview)"
      >
        {{ playing ? '❚❚' : '▶' }}
      </button>
      <span class="rank">{{ rank }}</span>
    </div>

    <div class="body">
      <h3 :title="rec.title">{{ rec.title }}</h3>
      <p class="artist" :title="rec.name">{{ rec.name }}</p>
      <p class="stats faint">
        {{ rec.listeners }} auditeurs ListenBrainz<template v-if="info?.album"> · {{ info.album }}</template>
        <template v-if="loaded && !info?.preview"> · pas d'extrait</template>
      </p>
      <p v-if="because" class="because muted">
        parce que tu aimes <strong>{{ because }}</strong>
      </p>
      <p
        v-if="spotifyLike && SPOTIFY_LIKE_TEXT[spotifyLike]"
        class="spotify-like small"
        :class="{ ok: spotifyLike === 'liked', faint: spotifyLike !== 'liked' }"
      >
        {{ SPOTIFY_LIKE_TEXT[spotifyLike] }}
      </p>
      <div class="links small">
        <a v-if="info?.deezer" :href="info.deezer" target="_blank" rel="noopener">Deezer</a>
        <button
          v-if="canPlaySpotify"
          class="ghost spotify-play"
          title="Écouter le morceau entier sur ton appareil Spotify"
          @click="emit('playSpotify')"
        >
          ▶ Spotify
        </button>
        <a v-else :href="spotifySearch" target="_blank" rel="noopener">Spotify</a>
      </div>
    </div>

    <div class="actions">
      <button class="small" title="Ajouter à tes titres aimés" @click="emit('like')">♥ J'aime</button>
      <button class="ghost small" title="Je n'aime pas ce titre" @click="emit('dislikeTrack')">Pas ce titre</button>
      <button class="ghost small" title="Ne plus proposer cet artiste" @click="emit('dislikeArtist')">
        Pas l'artiste
      </button>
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

.placeholder {
  font-size: 44px;
  color: var(--faint);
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
  gap: 4px;
  padding: 12px 14px 6px;
}

h3,
.artist {
  margin: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

h3 {
  font-size: 16px;
}

.artist {
  font-size: 14px;
  color: var(--accent);
}

.stats {
  margin: 0;
  font-size: 12px;
}

.because {
  margin: 2px 0 0;
  font-size: 13px;
}

.because strong {
  color: var(--text);
  font-weight: 500;
}

.spotify-like {
  margin: 2px 0 0;
}

.spotify-like.ok {
  color: #1db954;
}

.spotify-play {
  padding: 0;
  border: none;
  background: none;
  color: #1db954;
  font-size: 12px;
}

.links {
  display: flex;
  gap: 12px;
  margin-top: auto;
  padding-top: 4px;
}

.small {
  font-size: 12px;
}

.actions {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 4px;
  padding: 8px 14px 12px;
}
</style>
