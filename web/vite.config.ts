import vue from '@vitejs/plugin-vue'
import { defineConfig } from 'vite'

// En développement, Vite sert la page et relaie /api vers le serveur Python (tunearth serve).
export default defineConfig({
  plugins: [vue()],
  server: {
    host: '127.0.0.1',
    port: 5173,
    proxy: { '/api': 'http://127.0.0.1:8765' },
  },
})
