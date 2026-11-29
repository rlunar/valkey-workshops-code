import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      '/api': 'http://localhost:8081'
    }
  },
  // Relative asset and API paths, so the built app also works under a path prefix such as
  // code-server's /proxy/8081/ on the workshop instance.
  base: './'
})
