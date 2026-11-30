import vue from '@vitejs/plugin-vue'
import { defineConfig } from 'vite'

// dev 代理到本地 FastAPI；build 产物由 FastAPI 静态托管
export default defineConfig({
  plugins: [vue()],
  server: {
    proxy: { '/api': 'http://127.0.0.1:8900' }
  },
})
