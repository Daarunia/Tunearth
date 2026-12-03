<script setup lang="ts">
import { onMounted, ref } from 'vue'
import {
  createSpotifyPlaylist,
  disconnectSpotify,
  setSpotifyClientId,
  spotifyStatus,
  type SpotifyStatus,
  type TrackRecommendation,
} from '../api'

const props = defineProps<{ tracks: TrackRecommendation[] }>()

const asTracks = () => props.tracks.map((r) => ({ artist: r.name, title: r.title }))

// --- Liste en texte, pour un convertisseur (TuneMyMusic, Soundiiz) ---
/** Une ligne « Artiste - Titre » par morceau. */
const playlistText = () =>
  asTracks()
    .map((t) => `${t.artist} - ${t.title}`)
    .join('\n')
const copied = ref(false)
const message = ref('')
const failed = ref(false)

function say(text: string, error = false) {
  message.value = text
  failed.value = error
}

async function copyList() {
  try {
    await navigator.clipboard.writeText(playlistText())
    copied.value = true
    setTimeout(() => (copied.value = false), 2000)
  } catch {
    say('Copie impossible : utilise plutôt « Télécharger ».', true)
  }
}

function downloadList() {
  const url = URL.createObjectURL(new Blob([playlistText() + '\n'], { type: 'text/plain;charset=utf-8' }))
  const link = document.createElement('a')
  link.href = url
  link.download = 'tunearth-playlist.txt'
  link.click()
  URL.revokeObjectURL(url)
}

// --- Playlist créée directement sur ton compte Spotify ---
const spotify = ref<SpotifyStatus | null>(null)
const clientId = ref('')
const creating = ref(false)
const playlistUrl = ref<string | null>(null)

/** Retour de la page de connexion Spotify : ?spotify=connected|refused|failed, retiré de l'adresse. */
function readLoginResult() {
  const params = new URLSearchParams(location.search)
  const result = params.get('spotify')
  if (!result) return
  params.delete('spotify')
  const query = params.toString()
  history.replaceState(null, '', location.pathname + (query ? `?${query}` : ''))
  if (result === 'connected') say('Compte Spotify connecté.')
  else if (result === 'refused') say('Connexion Spotify annulée.', true)
  else say("Connexion Spotify échouée : vérifie l'adresse de retour de ton app (http://127.0.0.1:8765/callback).", true)
}

onMounted(async () => {
  readLoginResult()
  try {
    spotify.value = await spotifyStatus()
  } catch {
    spotify.value = null
  }
})

async function saveClientId() {
  try {
    spotify.value = await setSpotifyClientId(clientId.value)
    clientId.value = ''
    say('')
  } catch (error) {
    say((error as Error).message, true)
  }
}

async function createPlaylist() {
  const date = new Date().toLocaleDateString('fr-FR', { day: 'numeric', month: 'long', year: 'numeric' })
  const name = prompt('Nom de la playlist :', `Tunearth – ${date}`)
  if (name === null) return
  creating.value = true
  playlistUrl.value = null
  say(`Recherche de ${props.tracks.length} titres sur Spotify…`)
  try {
    const result = await createSpotifyPlaylist(name, asTracks())
    playlistUrl.value = result.url
    const missing = result.missing.length
    say(
      `${result.added} titre${result.added > 1 ? 's' : ''} ajouté${result.added > 1 ? 's' : ''}` +
        (missing ? `, ${missing} introuvable${missing > 1 ? 's' : ''} sur Spotify.` : '.'),
    )
  } catch (error) {
    say((error as Error).message, true)
  } finally {
    creating.value = false
  }
}

async function disconnect() {
  spotify.value = await disconnectSpotify()
  say('Compte Spotify déconnecté.')
}
</script>

<template>
  <div class="export">
    <template v-if="spotify?.connected">
      <button class="small" :disabled="creating || !tracks.length" @click="createPlaylist">
        {{ creating ? 'Création…' : 'Créer la playlist sur Spotify' }}
      </button>
      <a v-if="playlistUrl" :href="playlistUrl" target="_blank" rel="noopener">Ouvrir dans Spotify</a>
      <a
        v-if="!spotify.can_like"
        href="/api/spotify/login"
        title="Ta connexion date d'avant le like : reconnecte-toi une fois pour autoriser Tunearth à liker"
        >Reconnecter pour liker sur Spotify</a
      >
      <button class="ghost small" title="Oublier la connexion à ton compte" @click="disconnect">Déconnecter</button>
    </template>
    <a v-else-if="spotify?.configured" class="button small" href="/api/spotify/login">Connecter Spotify</a>
    <form v-else-if="spotify" class="client-id" @submit.prevent="saveClientId">
      <input v-model="clientId" placeholder="Client ID de ton app Spotify" aria-label="Client ID Spotify" />
      <button class="ghost small" type="submit" :disabled="!clientId.trim()">Enregistrer</button>
    </form>

    <span class="sep faint">ou</span>
    <button class="ghost small" @click="copyList">{{ copied ? 'Copié ✓' : 'Copier la liste' }}</button>
    <button class="ghost small" @click="downloadList">Télécharger (.txt)</button>
    <p v-if="message" class="message" :class="{ error: failed, muted: !failed }">{{ message }}</p>
  </div>
</template>

<style scoped>
/* Pas de classe « small » à la racine : le style « .small { margin: 0 } » de la page lui retirerait ses marges. */
.export {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 12px;
  margin: 4px 0 20px;
  font-size: 13px;
}

.button {
  display: inline-block;
  padding: 6px 12px;
  border-radius: 8px;
  background: #1db954;
  color: #0b1a10;
  font-weight: 600;
  text-decoration: none;
}

.client-id {
  display: flex;
  gap: 6px;
}

.client-id input {
  width: 260px;
}

.message {
  flex-basis: 100%;
  margin: 0;
}
</style>
