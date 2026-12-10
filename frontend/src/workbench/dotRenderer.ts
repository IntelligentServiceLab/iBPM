import { randomUuid } from '../browserCrypto'

const MAX_DOT_BYTES = 2 * 1024 * 1024
const RENDER_TIMEOUT_MS = 8_000

export function sanitizeGraphvizSvg(svg: string): string {
  const document = new DOMParser().parseFromString(svg, 'image/svg+xml')
  if (document.querySelector('parsererror')) throw new Error('Graphviz returned invalid SVG.')

  document.querySelectorAll('script, foreignObject, iframe, object, embed, image, use').forEach((node) => node.remove())
  document.querySelectorAll('*').forEach((element) => {
    Array.from(element.attributes).forEach((attribute) => {
      const name = attribute.name.toLowerCase()
      const value = attribute.value.trim().toLowerCase()
      if (
        name.startsWith('on') ||
        name === 'href' ||
        name === 'xlink:href' ||
        value.includes('javascript:') ||
        value.includes('data:text/html') ||
        value.includes('url(')
      ) {
        element.removeAttribute(attribute.name)
      }
    })
  })

  const root = document.documentElement
  root.setAttribute('role', 'img')
  root.setAttribute('aria-label', 'Process diagram preview')
  root.removeAttribute('width')
  root.removeAttribute('height')
  return new XMLSerializer().serializeToString(root)
}

export function renderDot(dot: string): Promise<string> {
  if (new TextEncoder().encode(dot).byteLength > MAX_DOT_BYTES) {
    return Promise.reject(new Error('The DOT file exceeds the 2 MB preview limit.'))
  }
  if (typeof Worker === 'undefined') return Promise.reject(new Error('This browser does not support background diagram rendering.'))

  return new Promise((resolve, reject) => {
    const worker = new Worker(new URL('./dotPreview.worker.ts', import.meta.url), { type: 'module' })
    const id = randomUuid()
    const timeout = window.setTimeout(() => {
      worker.terminate()
      reject(new Error('Diagram rendering timed out. Try again or download the source.'))
    }, RENDER_TIMEOUT_MS)

    worker.addEventListener('message', (event: MessageEvent<{ id: string; svg?: string; error?: string }>) => {
      if (event.data.id !== id) return
      window.clearTimeout(timeout)
      worker.terminate()
      if (event.data.error || !event.data.svg) reject(new Error(event.data.error || 'Diagram rendering failed.'))
      else {
        try {
          resolve(sanitizeGraphvizSvg(event.data.svg))
        } catch (error) {
          reject(error)
        }
      }
    })
    worker.addEventListener('error', () => {
      window.clearTimeout(timeout)
      worker.terminate()
      reject(new Error('The diagram renderer could not be loaded.'))
    })
    worker.postMessage({ id, dot })
  })
}
