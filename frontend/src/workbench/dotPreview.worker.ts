const MAX_DOT_BYTES = 2 * 1024 * 1024

interface RenderRequest {
  id: string
  dot: string
}

self.addEventListener('message', async (event: MessageEvent<RenderRequest>) => {
  const { id, dot } = event.data
  try {
    if (new TextEncoder().encode(dot).byteLength > MAX_DOT_BYTES) {
      throw new Error('The DOT file exceeds the 2 MB preview limit.')
    }
    const { instance } = await import('@viz-js/viz')
    const viz = await instance()
    const result = viz.render(dot, { format: 'svg', engine: 'dot' })
    if (result.status !== 'success') {
      throw new Error(result.errors.map((item) => item.message).join('; ') || 'Graphviz could not parse the DOT file.')
    }
    self.postMessage({ id, svg: result.output })
  } catch (error) {
    self.postMessage({ id, error: error instanceof Error ? error.message : 'DOT rendering failed.' })
  }
})
