import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig(({ mode }) => ({
  plugins: [react()],
  build: mode === 'mobile' ? {
    // No dynamic module fetches across an iOS custom scheme.
    modulePreload: false, cssCodeSplit: false, target: ['chrome100', 'safari16'],
    rollupOptions: { output: { inlineDynamicImports: true, format: 'iife' } },
  } : {
    rollupOptions: {
      output: {
        manualChunks: {
          vendor: ['react', 'react-dom', 'react-router-dom'],
        },
      },
    },
  },
  server: {
    host: '127.0.0.1',
    port: 5180,
    proxy: {
      '/api': { target: 'http://127.0.0.1:8765', changeOrigin: true },
    },
  },
}))
