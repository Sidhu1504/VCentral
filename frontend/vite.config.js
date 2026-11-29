import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import { fileURLToPath } from 'node:url'

const docs = fileURLToPath(new URL('../docs', import.meta.url))

export default defineConfig({
  plugins: [react()],
  // The Help page shows docs/USER_GUIDE.md, kept in one place for the repository and the app.
  resolve: { alias: { '@docs': docs } },
  server: {
    port: 5173,
    fs: { allow: ['.', docs] },
    proxy: { '/api': 'http://127.0.0.1:8000' },
  },
  build: {
    outDir: 'dist',
    chunkSizeWarningLimit: 1500,
    rollupOptions: {
      output: {
        manualChunks: { echarts: ['echarts'], antd: ['antd', '@ant-design/icons'] },
      },
    },
  },
})
