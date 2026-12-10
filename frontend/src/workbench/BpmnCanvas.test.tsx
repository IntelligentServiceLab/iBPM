import { render, waitFor } from '@testing-library/react'
import { createRef } from 'react'
import { describe, expect, it, vi } from 'vitest'
import BpmnCanvas, { type BpmnCanvasHandle } from './BpmnCanvas'

const { instances } = vi.hoisted(() => ({ instances: [] as any[] }))
vi.mock('bpmn-js/lib/Modeler', () => ({
  default: class {
    xml = ''
    selection = ['old-selected-node']
    destroy = vi.fn()
    on = vi.fn()
    stack = { canUndo: vi.fn(() => false), canRedo: vi.fn(() => false), undo: vi.fn(), redo: vi.fn() }
    constructor() { instances.push(this) }
    async importXML(xml: string) {
      if (xml === 'invalid') throw new Error('import failed')
      this.xml = xml
      return { warnings: [] }
    }
    async saveXML() { return { xml: this.xml } }
    get(name: string) {
      if (name === 'commandStack') return this.stack
      if (name === 'textRenderer') return { getExternalLabelBounds: vi.fn() }
      return { zoom: vi.fn().mockReturnValue(1), resized: vi.fn(), get: () => this.selection }
    }
  },
}))

describe('transactional candidate editor import', () => {
  it('reports command history changes and forwards undo and redo to the active editor', async () => {
    const ref = createRef<BpmnCanvasHandle>()
    const history = vi.fn()
    render(<BpmnCanvas ref={ref} xml="valid" onXmlChange={vi.fn()} onHistoryChange={history}
      onSelectionChange={vi.fn()} onElementContextMenu={vi.fn()} onError={vi.fn()} />)
    await waitFor(() => expect(history).toHaveBeenCalledWith({ canUndo: false, canRedo: false }))
    const modeler = instances.at(-1)
    const changed = modeler.on.mock.calls.find(([name]: [string]) => name === 'commandStack.changed')[1]
    modeler.stack.canUndo.mockReturnValue(true)
    changed()
    expect(history).toHaveBeenLastCalledWith({ canUndo: true, canRedo: false })
    ref.current?.undo()
    expect(modeler.stack.undo).toHaveBeenCalledOnce()
    modeler.stack.canUndo.mockReturnValue(false)
    modeler.stack.canRedo.mockReturnValue(true)
    changed()
    expect(history).toHaveBeenLastCalledWith({ canUndo: false, canRedo: true })
    ref.current?.redo()
    expect(modeler.stack.redo).toHaveBeenCalledOnce()
  })
  it('retains the original modeler, edited XML and selection on candidate failure', async () => {
    const ref = createRef<BpmnCanvasHandle>()
    const selection = vi.fn()
    render(<BpmnCanvas ref={ref} xml="edited-original" onXmlChange={vi.fn()}
      onSelectionChange={selection} onElementContextMenu={vi.fn()} onError={vi.fn()} />)
    await waitFor(() => expect(instances.length).toBeGreaterThan(0))
    await waitFor(async () => expect(await ref.current?.saveXml()).toBe('edited-original'))
    const original = instances.at(-1)
    await expect(ref.current?.replaceXml('invalid')).rejects.toThrow('import failed')
    expect(original.destroy).not.toHaveBeenCalled()
    expect(original.selection).toEqual(['old-selected-node'])
    expect(await ref.current?.saveXml()).toBe('edited-original')
    expect(instances.at(-1).destroy).toHaveBeenCalledOnce()
    expect(selection).not.toHaveBeenCalled()
    await ref.current?.replaceXml('new-valid')
    expect(original.destroy).toHaveBeenCalledOnce()
    expect(await ref.current?.saveXml()).toBe('new-valid')
  })
})
