import { forwardRef, useEffect, useImperativeHandle, useRef } from 'react'
import type { BpmnElementType } from './types'
import { BPMN_TEXT_RENDERER_CONFIG } from './bpmnTextStyle'
import { widenExternalLabels } from './widenExternalLabels'

import 'bpmn-js/dist/assets/diagram-js.css'
import 'bpmn-js/dist/assets/bpmn-js.css'
import 'bpmn-js/dist/assets/bpmn-font/css/bpmn.css'

export interface BpmnCanvasHandle {
  replaceXml(xml: string): Promise<void>
  startCreate(type: BpmnElementType, event: MouseEvent | PointerEvent): void
  activateHand(event: MouseEvent | PointerEvent): void
  activateLasso(event: MouseEvent | PointerEvent): void
  activateSpace(event: MouseEvent | PointerEvent): void
  activateGlobalConnect(event: MouseEvent | PointerEvent): void
  connectSelected(): void
  deleteSelected(): void
  renameSelected(label: string): void
  undo(): void
  redo(): void
  fitViewport(): void
  zoomIn(): void
  zoomOut(): void
  saveXml(): Promise<string | null>
  saveSvg(): Promise<string | null>
}

interface BpmnCanvasProps {
  onHistoryChange?: (history: { canUndo: boolean; canRedo: boolean }) => void
  allowImportWarnings?: boolean
  xml: string
  onXmlChange: (xml: string) => void
  onSelectionChange: (elements: Array<{ id: string; type: string; label?: string }>) => void
  onElementContextMenu: (element: { id: string; type: string; label?: string }) => void
  onError: (message: string) => void
}

const ELEMENT_TYPES: Record<BpmnElementType, string> = {
  startEvent: 'bpmn:StartEvent',
  intermediateEvent: 'bpmn:IntermediateThrowEvent',
  endEvent: 'bpmn:EndEvent',
  task: 'bpmn:Task',
  userTask: 'bpmn:UserTask',
  serviceTask: 'bpmn:ServiceTask',
  manualTask: 'bpmn:ManualTask',
  subprocess: 'bpmn:SubProcess',
  exclusiveGateway: 'bpmn:ExclusiveGateway',
  parallelGateway: 'bpmn:ParallelGateway',
  inclusiveGateway: 'bpmn:InclusiveGateway',
  participant: 'bpmn:Participant',
  dataObjectReference: 'bpmn:DataObjectReference',
  dataStoreReference: 'bpmn:DataStoreReference',
  textAnnotation: 'bpmn:TextAnnotation',
  group: 'bpmn:Group',
}

type BpmnModelerInstance = InstanceType<(typeof import('bpmn-js/lib/Modeler'))['default']>

function fitViewportCentered(canvas: any) {
  // diagram-js only centers small diagrams when the optional center argument
  // is present; the coordinates themselves are not used by fit-viewport.
  canvas.zoom('fit-viewport', { x: 0, y: 0 })
  canvas.zoom(canvas.zoom() * 0.9)
}

const BpmnCanvas = forwardRef<BpmnCanvasHandle, BpmnCanvasProps>(function BpmnCanvas(
  { xml, onXmlChange, onSelectionChange, onElementContextMenu, onError, allowImportWarnings = false, onHistoryChange },
  ref,
) {
  const containerRef = useRef<HTMLDivElement>(null)
  const modelerRef = useRef<BpmnModelerInstance | null>(null)
  const replaceXmlRef = useRef<((xml: string) => Promise<void>) | null>(null)
  const pendingViewportFitRef = useRef(false)
  const selectionRef = useRef<any[]>([])
  const xmlCallbackRef = useRef(onXmlChange)
  const selectionCallbackRef = useRef(onSelectionChange)
  const contextMenuCallbackRef = useRef(onElementContextMenu)
  const errorCallbackRef = useRef(onError)
  const historyCallbackRef = useRef(onHistoryChange)
  historyCallbackRef.current = onHistoryChange
  xmlCallbackRef.current = onXmlChange
  selectionCallbackRef.current = onSelectionChange
  contextMenuCallbackRef.current = onElementContextMenu
  errorCallbackRef.current = onError

  useEffect(() => {
    if (!containerRef.current) return undefined
    let disposed = false
    let activeModeler: BpmnModelerInstance | null = null
    let activeHost: HTMLDivElement | null = null

    const initializeModeler = async (nextXml = xml) => {
      const { default: BpmnModeler } = await import('bpmn-js/lib/Modeler')
      if (disposed || !containerRef.current) return

      const host = document.createElement('div')
      // Library browsing keeps this canvas mounted but hidden. Import candidates
      // need a measurable viewport before fitting, without exposing/replacing the draft.
      const hidden = !containerRef.current.clientWidth || !containerRef.current.clientHeight
      host.style.cssText = hidden
        ? 'position:fixed;left:-10000px;top:0;width:960px;height:640px;visibility:hidden;'
        : 'position:absolute;inset:0;width:100%;height:100%;visibility:hidden;'
      // A fixed child of a display:none ancestor is still unmeasurable.
      if (hidden) document.body.append(host)
      else containerRef.current.append(host)
      const modeler = new BpmnModeler({
        container: host,
        textRenderer: BPMN_TEXT_RENDERER_CONFIG,
      })
      widenExternalLabels(modeler)
      try {
        const imported = await modeler.importXML(nextXml)
        if (imported.warnings?.length && !allowImportWarnings) throw new Error('BPMN import warnings')
        fitViewportCentered(modeler.get<any>('canvas'))
      } catch (reason) {
        modeler.destroy()
        host.remove()
        throw reason
      }
      if (disposed) { modeler.destroy(); host.remove(); return }
      activeModeler?.destroy()
      activeHost?.remove()
      activeModeler = modeler
      activeHost = host
      modelerRef.current = modeler
      selectionRef.current = []
      containerRef.current.append(host)
      host.style.cssText = 'position:absolute;inset:0;width:100%;height:100%;visibility:visible;'
      pendingViewportFitRef.current = hidden
      const updateHistory = () => {
        const stack = modeler.get<any>('commandStack')
        historyCallbackRef.current?.({ canUndo: stack.canUndo(), canRedo: stack.canRedo() })
      }
      updateHistory()

      modeler.on('selection.changed', (event) => {
        selectionRef.current = event.newSelection || []
        selectionCallbackRef.current(
          selectionRef.current.map((element) => ({
            id: element.id,
            type: element.type,
            label: element.businessObject?.name,
          })),
        )
      })
      modeler.on('element.contextmenu', (event) => {
        event.originalEvent?.preventDefault()
        const element = event.element
        if (!element || element.type === 'bpmn:Process' || element.type === 'bpmn:Collaboration') return

        modeler.get<any>('selection').select(element)
        contextMenuCallbackRef.current({
          id: element.id,
          type: element.type,
          label: element.businessObject?.name,
        })
      })
      modeler.on('commandStack.changed', () => {
        updateHistory()
        void modeler
          .saveXML({ format: true })
          .then(({ xml: nextXml }) => xmlCallbackRef.current(nextXml))
          .catch(() => errorCallbackRef.current('The current process draft could not be saved.'))
      })
    }
    replaceXmlRef.current = initializeModeler

    void initializeModeler().catch(() => {
      if (!disposed) {
        errorCallbackRef.current('The process editor could not be loaded. Refresh and try again.')
      }
    })

    return () => {
      disposed = true
      activeModeler?.destroy()
      modelerRef.current = null
      replaceXmlRef.current = null
      activeHost?.remove()
    }
  // Parent changes to `xml` are emitted by this modeler itself. Remounting via
  // the key prop is the explicit path for loading a new draft/suggestion.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  useEffect(() => {
    const container = containerRef.current
    if (!container || typeof ResizeObserver === 'undefined') return undefined
    let frame = 0
    const observer = new ResizeObserver(() => {
      cancelAnimationFrame(frame)
      frame = requestAnimationFrame(() => {
        if (!container.clientWidth || !container.clientHeight) return
        const canvas = modelerRef.current?.get<any>('canvas')
        canvas?.resized()
        if (canvas && pendingViewportFitRef.current) {
          fitViewportCentered(canvas)
          pendingViewportFitRef.current = false
        }
      })
    })
    observer.observe(container)
    return () => {
      cancelAnimationFrame(frame)
      observer.disconnect()
    }
  }, [])

  useImperativeHandle(ref, () => ({
    async replaceXml(nextXml: string) {
      if (!replaceXmlRef.current) throw new Error('Editor is not ready')
      await replaceXmlRef.current(nextXml)
    },
    startCreate(type, event) {
      const modeler = modelerRef.current
      if (!modeler) return
      const elementFactory = modeler.get<any>('elementFactory')
      const shape = elementFactory.createShape({ type: ELEMENT_TYPES[type] })
      modeler.get<any>('create').start(event, shape)
    },
    activateHand(event) {
      modelerRef.current?.get<any>('handTool').activateHand(event)
    },
    activateLasso(event) {
      modelerRef.current?.get<any>('lassoTool').activateSelection(event)
    },
    activateSpace(event) {
      modelerRef.current?.get<any>('spaceTool').activateSelection(event)
    },
    activateGlobalConnect(event) {
      modelerRef.current?.get<any>('globalConnect').start(event)
    },
    connectSelected() {
      const modeler = modelerRef.current
      if (!modeler || selectionRef.current.length !== 2) return
      const modeling = modeler.get<any>('modeling')
      modeling.connect(selectionRef.current[0], selectionRef.current[1], { type: 'bpmn:SequenceFlow' })
    },
    deleteSelected() {
      const modeler = modelerRef.current
      if (!modeler || selectionRef.current.length === 0) return
      modeler.get<any>('modeling').removeElements(selectionRef.current)
    },
    renameSelected(label) {
      const modeler = modelerRef.current
      if (!modeler || selectionRef.current.length !== 1 || !label.trim()) return
      modeler.get<any>('modeling').updateLabel(selectionRef.current[0], label.trim())
    },
    undo() {
      modelerRef.current?.get<any>('commandStack').undo()
    },
    redo() {
      modelerRef.current?.get<any>('commandStack').redo()
    },
    fitViewport() {
      const canvas = modelerRef.current?.get<any>('canvas')
      if (canvas) { canvas.resized(); fitViewportCentered(canvas) }
    },
    zoomIn() {
      const canvas = modelerRef.current?.get<any>('canvas')
      if (canvas) canvas.zoom(Math.min(canvas.zoom() + 0.15, 4))
    },
    zoomOut() {
      const canvas = modelerRef.current?.get<any>('canvas')
      if (canvas) canvas.zoom(Math.max(canvas.zoom() - 0.15, 0.2))
    },
    async saveXml() {
      if (!modelerRef.current) return null
      const result = await modelerRef.current.saveXML({ format: true })
      return result.xml
    },
    async saveSvg() {
      if (!modelerRef.current) return null
      const result = await modelerRef.current.saveSVG()
      return result.svg
    },
  }))

  return <div ref={containerRef} className="bpmn-canvas" aria-label="Editable process canvas" />
})

export default BpmnCanvas
