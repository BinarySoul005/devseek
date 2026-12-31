import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// In development, /api requests go to the local FastAPI server.
// In production, set VITE_API_URL to the deployed API origin, or leave it
// empty when one web service serves both the API and this built page.
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      '/api': {
        target: process.env.VITE_API_PROXY || 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
    },
  },
})
