import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [react()],
  server: {
    host: '127.0.0.1',
    port: 5173,
    proxy: {
      '/api/auth': {
        target: 'http://127.0.0.1:8780',
        changeOrigin: true,
      },
      '/api/wallet': {
        target: 'http://127.0.0.1:8780',
        changeOrigin: true,
      },
      '/api/cloud-jobs': {
        target: 'http://127.0.0.1:8780',
        changeOrigin: true,
      },
      '/api/devices': {
        target: 'http://127.0.0.1:8780',
        changeOrigin: true,
      },
      '/api/cloud': {
        target: 'http://127.0.0.1:8780',
        changeOrigin: true,
      },
      '/api': {
        target: 'http://127.0.0.1:8770',
        changeOrigin: true,
      },
    },
  },
})
