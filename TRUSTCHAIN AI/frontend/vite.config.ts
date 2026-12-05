
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

const backendTarget = process.env.VITE_BACKEND_TARGET || 'http://127.0.0.1:8000'

const apiProxy = {
  '/api': {
    target: backendTarget,
    changeOrigin: true,
  },
  '/health': {
    target: backendTarget,
    changeOrigin: true,
  },
  '/ready': {
    target: backendTarget,
    changeOrigin: true,
  },
  '/metrics': {
    target: backendTarget,
    changeOrigin: true,
  },
}

export default defineConfig({
  plugins: [react()],

  base: '/',

  build: {
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (!id.includes('node_modules')) return undefined

          if (
            id.includes('/node_modules/react/') ||
            id.includes('\\node_modules\\react\\') ||
            id.includes('/node_modules/react-dom/') ||
            id.includes('\\node_modules\\react-dom\\') ||
            id.includes('/node_modules/scheduler/') ||
            id.includes('\\node_modules\\scheduler\\') ||
            id.includes('/node_modules/react-router/') ||
            id.includes('\\node_modules\\react-router\\') ||
            id.includes('/node_modules/react-router-dom/') ||
            id.includes('\\node_modules\\react-router-dom\\')
          ) {
            return 'vendor-react'
          }

          if (
            id.includes('/node_modules/framer-motion/') ||
            id.includes('\\node_modules\\framer-motion\\')
          ) {
            return 'vendor-motion'
          }

          if (
            id.includes('/node_modules/recharts/') ||
            id.includes('\\node_modules\\recharts\\')
          ) {
            return 'vendor-charts'
          }

          if (
            id.includes('/node_modules/@xyflow/') ||
            id.includes('\\node_modules\\@xyflow\\')
          ) {
            return 'vendor-graph'
          }

          if (
            id.includes('/node_modules/lucide-react/') ||
            id.includes('\\node_modules\\lucide-react\\')
          ) {
            return 'vendor-icons'
          }

          return undefined
        },
      },
    },
  },

  server: {
    port: 5173,
    proxy: apiProxy,
  },

  preview: {
    port: 4173,
    proxy: apiProxy,
  },
})
