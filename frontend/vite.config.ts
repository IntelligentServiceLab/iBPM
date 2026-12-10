import { defineConfig } from 'vitest/config'
import react from '@vitejs/plugin-react'
import { gzipSync } from 'node:zlib'
import type { Plugin } from 'vite'

const KILOBYTE = 1_000

const CHUNK_BUDGETS = {
  applicationEntry: { label: 'application entry', raw: 300 * KILOBYTE, gzip: 90 * KILOBYTE },
  bpmnModeler: { label: 'BPMN modeler lazy chunk', raw: 600 * KILOBYTE, gzip: 180 * KILOBYTE },
  dotPreviewWorker: { label: 'DOT preview worker', raw: 1_400 * KILOBYTE, gzip: 520 * KILOBYTE },
  other: { label: 'other JavaScript chunk', raw: 500 * KILOBYTE, gzip: 150 * KILOBYTE },
} as const

type ChunkBudget = (typeof CHUNK_BUDGETS)[keyof typeof CHUNK_BUDGETS]

function budgetScale() {
  const raw = process.env.FLOWSEEK_CHUNK_BUDGET_SCALE
  if (raw === undefined) return 1
  const scale = Number(raw)
  if (!Number.isFinite(scale) || scale <= 0 || scale > 1) {
    throw new Error('FLOWSEEK_CHUNK_BUDGET_SCALE must be greater than 0 and no greater than 1.')
  }
  return scale
}

function chunkBudgetPlugin(): Plugin {
  return {
    name: 'flowseek-chunk-budgets',
    generateBundle(_options, bundle) {
      const scale = budgetScale()
      for (const output of Object.values(bundle)) {
        if (output.type !== 'chunk') continue

        const normalizedModules = Object.keys(output.modules).map((id) => id.replaceAll('\\', '/'))
        const normalizedFacade = output.facadeModuleId?.replaceAll('\\', '/') ?? ''
        let budget: ChunkBudget
        if (
          normalizedFacade.endsWith('/dotPreview.worker.ts')
          || normalizedModules.some((id) => id.endsWith('/dotPreview.worker.ts'))
        ) {
          budget = CHUNK_BUDGETS.dotPreviewWorker
        } else if (
          normalizedFacade.includes('/bpmn-js/lib/Modeler')
          || normalizedModules.some((id) => id.includes('/bpmn-js/lib/Modeler'))
        ) {
          budget = CHUNK_BUDGETS.bpmnModeler
        } else if (output.isEntry) {
          budget = CHUNK_BUDGETS.applicationEntry
        } else {
          budget = CHUNK_BUDGETS.other
        }

        const rawBytes = Buffer.byteLength(output.code)
        const gzipBytes = gzipSync(output.code).byteLength
        const rawLimit = Math.floor(budget.raw * scale)
        const gzipLimit = Math.floor(budget.gzip * scale)
        if (rawBytes > rawLimit || gzipBytes > gzipLimit) {
          this.error(
            `[chunk-budget] ${budget.label} ${output.fileName} is `
            + `${(rawBytes / KILOBYTE).toFixed(1)} kB raw / ${(gzipBytes / KILOBYTE).toFixed(1)} kB gzip; `
            + `limits are ${(rawLimit / KILOBYTE).toFixed(1)} kB raw / ${(gzipLimit / KILOBYTE).toFixed(1)} kB gzip.`,
          )
        }
      }
    },
  }
}

// https://vite.dev/config/
export default defineConfig({
  plugins: [react(), chunkBudgetPlugin()],
  build: {
    // The Graphviz worker is intentionally lazy and has its own stricter budget above.
    chunkSizeWarningLimit: 1_400,
  },
  worker: {
    plugins: () => [chunkBudgetPlugin()],
  },
  server: {
    proxy: {
      '/api': {
        target: process.env.VITE_PROXY_TARGET || 'http://127.0.0.1:8000',
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/api/, ''),
      },
    },
  },
  test: {
    environment: 'jsdom',
    setupFiles: './src/test-setup.ts',
    globals: true,
  },
})
