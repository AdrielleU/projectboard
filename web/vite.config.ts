import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    host: '127.0.0.1',
    port: 22200,
    strictPort: true,
    // changeOrigin stays off: the API compares the Host and Origin headers
    proxy: { '/api': { target: 'http://127.0.0.1:22210', changeOrigin: false } },
  },
  test: { environment: 'jsdom' },
})
