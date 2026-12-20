import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

// 开发代理：
//   /api → FastAPI REST
//   /ws  → FastAPI WebSocket（任务进度实时推送，必须 ws:true）
export default defineConfig({
  plugins: [vue()],
  server: {
    port: 5173,
    proxy: {
      "/api/v1": { target: "http://127.0.0.1:8000", changeOrigin: true },
      '/ws': { target: 'http://localhost:8000', ws: true },   // 批次 21：任务进度 WebSocket
      // 其余 /api/* 不再转发：浏览器插件的 /api/ext/* 请求止步于 vite，不进后端日志
      // '/api': { target: 'http://127.0.0.1:8000', changeOrigin: true },
      // '/ws':  { target: 'ws://127.0.0.1:8000', ws: true },
    },
  },
})
