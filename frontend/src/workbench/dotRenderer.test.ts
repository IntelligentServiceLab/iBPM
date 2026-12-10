import { describe, expect, it } from 'vitest'
import { sanitizeGraphvizSvg } from './dotRenderer'

describe('DOT SVG sanitizer', () => {
  it('removes scripts, external resources, event handlers and dangerous links', () => {
    const output = sanitizeGraphvizSvg('<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script><image href="https://example.com/x.png"/><a href="javascript:alert(1)"><path onclick="alert(1)" style="fill:url(http://evil)"/></a><text>安全节点</text></svg>')
    expect(output).toContain('安全节点')
    expect(output).not.toMatch(/script|image|javascript:|onclick|url\(/i)
    expect(output).toContain('aria-label="Process diagram preview"')
  })
})
