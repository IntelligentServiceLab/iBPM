import { useEffect, useState, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import type { BpmnElementType } from './types'

interface SelectedElement { id: string; type: string; label?: string }
interface WorkbenchPaletteProps {
  selected: SelectedElement[]
  selectedLabel: string
  inspectorOpen: boolean
  onSelectedLabelChange: (value: string) => void
  onInspectorClose: () => void
  onCreate: (type: BpmnElementType, event: MouseEvent) => void
  onActivateTool: (tool: 'hand' | 'lasso' | 'space' | 'connect', event: MouseEvent) => void
  onRename: () => void
  onDelete: () => void
}

const COMMON_ELEMENTS: Array<[BpmnElementType, string, string]> = [
  ['startEvent', 'bpmn-icon-start-event-none', 'Start event'],
  ['intermediateEvent', 'bpmn-icon-intermediate-event-none', 'Intermediate event'],
  ['endEvent', 'bpmn-icon-end-event-none', 'End event'],
  ['task', 'bpmn-icon-task', 'Task'],
  ['subprocess', 'bpmn-icon-subprocess-expanded', 'Sub-process'],
  ['exclusiveGateway', 'bpmn-icon-gateway-xor', 'Exclusive gateway'],
  ['parallelGateway', 'bpmn-icon-gateway-parallel', 'Parallel gateway'],
  ['inclusiveGateway', 'bpmn-icon-gateway-or', 'Inclusive gateway'],
]

const ADVANCED_ELEMENTS: Array<[BpmnElementType, string, string]> = [
  ['userTask', 'bpmn-icon-user-task', 'User task'],
  ['serviceTask', 'bpmn-icon-service-task', 'Service task'],
  ['manualTask', 'bpmn-icon-manual-task', 'Manual task'],
  ['participant', 'bpmn-icon-participant', 'Participant / pool'],
  ['dataObjectReference', 'bpmn-icon-data-object', 'Data object'],
  ['dataStoreReference', 'bpmn-icon-data-store', 'Data store'],
  ['textAnnotation', 'bpmn-icon-text-annotation', 'Text annotation'],
  ['group', 'bpmn-icon-group', 'Group'],
]

interface ToolButtonProps {
  id: string
  label: string
  description: string
  className?: string
  children: ReactNode
  onClick: (event: React.MouseEvent<HTMLButtonElement>) => void
}

interface TooltipPosition { top: number; left: number; placement: 'right' | 'below' }

function useFloatingTooltip(id: string, label: string, description: string) {
  const [position, setPosition] = useState<TooltipPosition | null>(null)

  useEffect(() => {
    if (!position) return undefined
    const dismiss = () => setPosition(null)
    window.addEventListener('scroll', dismiss, true)
    window.addEventListener('resize', dismiss)
    return () => {
      window.removeEventListener('scroll', dismiss, true)
      window.removeEventListener('resize', dismiss)
    }
  }, [position])

  const show = (anchor: HTMLElement) => {
    const rect = anchor.getBoundingClientRect()
    const canOpenRight = rect.right + 250 <= window.innerWidth
    setPosition(canOpenRight
      ? { top: Math.min(window.innerHeight - 44, Math.max(44, rect.top + rect.height / 2)), left: rect.right + 12, placement: 'right' }
      : { top: rect.bottom + 9, left: Math.min(window.innerWidth - 120, Math.max(120, rect.left + rect.width / 2)), placement: 'below' })
  }

  const tooltip = position && typeof document !== 'undefined'
    ? createPortal(<span
        className="tool-tooltip floating-tooltip is-visible"
        id={id}
        role="tooltip"
        data-placement={position.placement}
        style={{ top: position.top, left: position.left }}
      ><strong>{label}</strong><span>{description}</span></span>, document.body)
    : null

  return { show, hide: () => setPosition(null), tooltip }
}

function ToolButton({ id, label, description, className = '', children, onClick }: ToolButtonProps) {
  const tooltipId = `tool-tip-${id}`
  const floatingTooltip = useFloatingTooltip(tooltipId, label, description)
  return <button
    className={`tool-button ${className}`.trim()}
    type="button"
    aria-label={label}
    aria-describedby={tooltipId}
    onClick={onClick}
    onMouseEnter={(event) => floatingTooltip.show(event.currentTarget)}
    onMouseLeave={floatingTooltip.hide}
    onFocus={(event) => floatingTooltip.show(event.currentTarget)}
    onBlur={floatingTooltip.hide}
  >
    {children}
    {floatingTooltip.tooltip}
  </button>
}

export default function WorkbenchPalette({ selected, selectedLabel, inspectorOpen, onSelectedLabelChange, onInspectorClose, onCreate, onActivateTool, onRename, onDelete }: WorkbenchPaletteProps) {
  const selectedElement = selected.length === 1 ? selected[0] : null
  const showInspector = inspectorOpen && selectedElement
  const identityTooltip = useFloatingTooltip('modeling-tools-tip', 'Modeling tools', 'Create and arrange BPMN elements.')
  const renderElement = ([type, icon, label]: [BpmnElementType, string, string]) => <ToolButton
    className="palette-item"
    id={type}
    key={type}
    label={label}
    description="Choose, then place on the canvas. Press Escape to cancel."
    onClick={(event) => onCreate(type, event.nativeEvent)}
  ><span className={`bpmn-tool-icon ${icon}`} aria-hidden="true" /></ToolButton>

  return <aside className="tool-rail" aria-label="Modeling tools">
    <div className="tool-rail-scroll">
      <div
        className="rail-identity"
        role="img"
        aria-label="Modeling tools"
        aria-describedby="modeling-tools-tip"
        tabIndex={0}
        onMouseEnter={(event) => identityTooltip.show(event.currentTarget)}
        onMouseLeave={identityTooltip.hide}
        onFocus={(event) => identityTooltip.show(event.currentTarget)}
        onBlur={identityTooltip.hide}
      >
        <svg aria-hidden="true" viewBox="0 0 24 24">
          <path d="M6 7.5 12 4l6 3.5v7L12 18l-6-3.5z" />
          <circle cx="6" cy="7.5" r="2.25" />
          <circle cx="18" cy="7.5" r="2.25" />
          <circle cx="12" cy="18" r="2.25" />
        </svg>
        {identityTooltip.tooltip}
      </div>
      <div className="palette-utilities" aria-label="Canvas tools">
        {([['hand', 'bpmn-icon-hand-tool', 'Pan canvas'], ['lasso', 'bpmn-icon-lasso-tool', 'Lasso selection'], ['space', 'bpmn-icon-space-tool', 'Adjust space'], ['connect', 'bpmn-icon-connection-multi', 'Global connect']] as const).map(([tool, icon, label]) => <ToolButton
          id={tool}
          key={tool}
          label={label}
          description="Activate this canvas tool. Press Escape to cancel."
          onClick={(event) => onActivateTool(tool, event.nativeEvent)}
        ><span className={icon} aria-hidden="true" /></ToolButton>)}
      </div>
      <div className="palette-list" aria-label="BPMN elements">
        {[...COMMON_ELEMENTS, ...ADVANCED_ELEMENTS].map(renderElement)}
      </div>
    </div>
    {showInspector && <section className="selection-inspector" aria-label="Element properties">
      <div className="inspector-heading">
        <div><span className="panel-kicker">SELECTED ELEMENT</span><h3>Element properties</h3></div>
        <button className="icon-button inspector-close" type="button" aria-label="Close element properties" onClick={onInspectorClose}>×</button>
      </div>
      <>
        <dl><div><dt>Type</dt><dd>{selectedElement.type.replace('bpmn:', '')}</dd></div><div><dt>ID</dt><dd title={selectedElement.id}>{selectedElement.id}</dd></div></dl>
        <label className="field-label" htmlFor="element-label">Element name</label>
        <input id="element-label" className="small-input" value={selectedLabel} onChange={(event) => onSelectedLabelChange(event.target.value)} placeholder="Enter an element name" />
        <div className="inspector-actions"><button className="secondary-button" type="button" onClick={onRename} disabled={!selectedLabel.trim()}>Rename</button><button className="danger-button" type="button" onClick={onDelete}>Delete</button></div>
      </>
    </section>}
  </aside>
}
