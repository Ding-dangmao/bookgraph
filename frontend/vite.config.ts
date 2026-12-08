import { defineConfig, loadEnv } from 'vite'
import vue from '@vitejs/plugin-vue'
import { fileURLToPath, URL } from 'node:url'

function loadMergedEnv(mode: string) {
  const cwd = process.cwd()
  const root = fileURLToPath(new URL('..', import.meta.url))
  return {
    ...loadEnv(mode, root, ''),
    ...loadEnv(mode, cwd, ''),
    ...process.env,
  }
}

function withOmniAuth(apiKey: string) {
  return (proxy: {
    on: (event: string, listener: (...args: any[]) => void) => void
  }) => {
    proxy.on('proxyReq', (proxyReq: { setHeader: (k: string, v: string) => void }, req: {
      headers: { authorization?: string }
    }) => {
      // Keep key on the Vite proxy side; browser never sees Authorization.
      if (apiKey && !req.headers.authorization) {
        proxyReq.setHeader('Authorization', `Bearer ${apiKey}`)
      }
    })
  }
}

export default defineConfig(({ mode }) => {
  const env = loadMergedEnv(mode)
  const proxyTarget =
    process.env.API_PROXY_TARGET || env.API_PROXY_TARGET || 'http://127.0.0.1:8088'
  const omniKey =
    env.OMNIROUTE_API_KEY ||
    env.EMBEDDING_API_KEY ||
    env.USABLE_LIST_API_KEY ||
    ''
  // 未配置时不启用对应代理，避免回落到硬编码的内网地址
  const usableTarget = env.OMNIROUTE_USABLE_URL || ''
  const inferenceTarget = env.OMNIROUTE_INFERENCE_URL || ''

  const omniProxy: Record<string, object> = {}
  if (usableTarget) {
    omniProxy['/omni-usable'] = {
      target: usableTarget,
      changeOrigin: true,
      rewrite: (path: string) => path.replace(/^\/omni-usable/, ''),
      configure: withOmniAuth(omniKey),
    }
  }
  if (inferenceTarget) {
    omniProxy['/omni-v1'] = {
      target: inferenceTarget,
      changeOrigin: true,
      rewrite: (path: string) => path.replace(/^\/omni-v1/, '/v1'),
      configure: withOmniAuth(omniKey),
    }
  }

  return {
    plugins: [vue()],
    resolve: {
      alias: {
        '@': fileURLToPath(new URL('./src', import.meta.url)),
      },
    },
    server: {
      host: '0.0.0.0',
      port: 5180,
      proxy: {
        '/api': {
          target: proxyTarget,
          changeOrigin: true,
        },
        '/health': {
          target: proxyTarget,
          changeOrigin: true,
        },
        '/docs': {
          target: proxyTarget,
          changeOrigin: true,
        },
        '/openapi.json': {
          target: proxyTarget,
          changeOrigin: true,
        },
        ...omniProxy,
      },
    },
    preview: {
      host: '0.0.0.0',
      port: 5180,
    },
  }
})
