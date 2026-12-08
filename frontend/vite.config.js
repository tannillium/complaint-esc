import react from '@vitejs/plugin-react'
import { defineConfig, loadEnv } from 'vite'

// The dashboard calls /api and /ws on its own origin; Vite forwards them to FastAPI.
// That keeps the browser on one origin (no CORS) and the API address in one place.
// Point it elsewhere with:  API_URL=http://localhost:8001 npm run dev
//
// /webhooks is forwarded too, for the Test chat page. The webhooks need the shared
// secret from the project's .env. The dev server adds that header itself, here in
// Node, so the secret never reaches browser code. A production build has no proxy,
// so Test chat only works under `npm run dev`.
export default defineConfig(({ mode }) => {
  const env = { ...loadEnv(mode, '..', ''), ...process.env }
  const api = env.API_URL || 'http://localhost:8000'
  const secret = env.WEBHOOK_SECRET || 'dev-secret-change-me'
  return {
    plugins: [react()],
    server: {
      port: 5173,
      proxy: {
        '/api': api,
        '/ws': { target: api.replace(/^http/, 'ws'), ws: true },
        '/webhooks': { target: api, headers: { 'X-Webhook-Secret': secret } },
      },
    },
  }
})
