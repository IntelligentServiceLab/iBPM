import { useCallback, useEffect, useRef, useState, type CSSProperties, type FormEvent } from 'react'
import './App.css'
import { ProcessConfirmation } from './library/DeleteProcessDialog'
import { randomUuid, sha256Text } from './browserCrypto'
import AssistantPanel from './workbench/AssistantPanel'
import BpmnCanvas, { type BpmnCanvasHandle } from './workbench/BpmnCanvas'
import { validateGeneratedBpmn } from './workbench/validateGeneratedBpmn'
import DotPreview from './workbench/DotPreview'
import ProcessInfoPanel from './workbench/ProcessInfoPanel'
import ResizableDivider from './workbench/ResizableDivider'
import { workbenchRepository, type WorkbenchRepository } from './workbench/repository'
import type {
  ConversationPhase,
  AssistantStrategy,
  ProcessModelDetail,
  SessionMessage,
} from './workbench/types'
import WorkbenchPalette from './workbench/WorkbenchPalette'
import { parseGenerationResult } from './workbench/importGeneration'
import ProcessLibraryPage from './library/ProcessLibraryPage'
import ControlHint from './workbench/ControlHint'
import AccountMenu from './auth/AccountMenu'
import { useAccount } from './auth/context'

interface AppProps { workbench?: WorkbenchRepository }
interface SelectedElement { id: string; type: string; label?: string }

const EXAMPLES = [
  { label: 'Accounts receivable invoicing', query: 'accounts receivable invoicing' },
  { label: 'Invoice and payment collection', query: 'send invoices and collect customer payments' },
  { label: 'Lunar research approval', query: 'plan approval for a lunar research expedition' },
]
const EXPERIMENT_EXAMPLES = [
  { label: 'Sequential workflow', query: 'Register the delivery, verify the address, and archive the delivery record, in that order.' },
  { label: 'Parallel workflow', query: 'Register the delivery. Then inspect the contents and verify the address in parallel. Both must finish before dispatching the parcel.' },
  { label: 'Exclusive decision', query: 'Inspect the parcel. If it is damaged, quarantine it; if it is intact, place it on the shelf. These are the only two outcomes. Record the decision after either path.' },
]

function preferredAssistantWidth() {
  return Math.max(300, Math.min(420, Math.round(window.innerWidth / 4)))
}
const MIN_ASSISTANT_WIDTH = 280
const DEFAULT_TOOL_PANEL_WIDTH = 88
const DEFAULT_PROCESS_INFO_WIDTH = 240
const MIN_TOOL_PANEL_WIDTH = 84
const MIN_CANVAS_WIDTH = 480
const DIVIDER_WIDTH = 10

const message = (role: SessionMessage['role'], content: string): SessionMessage => ({
  id: randomUuid(), role, content, createdAt: new Date().toISOString(),
})

const RECOMMENDATION_SUCCESS = 'A reference process from your library is now on the canvas.\n\nEdit it to fit your needs, or switch to Generate to create a new process.'
const RECOMMENDATION_EMPTY = 'No reference process was found. Switch to Generate to create one from your requirements.'

function generationError(code?: string | null): string {
  if (code === 'generation_deadline') return 'Generation took too long. Your current canvas has been kept.'
  if (code?.startsWith('unsupported_')) return 'This process uses a structure that is not supported yet. Your current canvas has been kept.'
  if (['invalid_block_gateways', 'invalid_block_branches', 'invalid_gateway_degree', 'invalid_branch_conditions', 'invalid_default_flow', 'recovery_error'].includes(code || '')) return 'The generated process has an inconsistent structure. Your current canvas has been kept.'
  if (code === 'llama_modify_not_enabled') return 'Automatic diagram changes are not enabled for this model. Edit the current canvas manually.'
  if (code === 'unsupported_plan') return 'The model reports unsupported control flow. Your current canvas has been kept.'
  if (code === 'llama_identity_or_output_invalid') return 'The model identity or response could not be verified. Your current canvas has been kept.'
  if (code === 'provider_truncated') return 'The model response ended before the complete process was returned. No repair or automatic retry was made; your canvas has been kept.'
  if (code === 'provider_context_limit') return 'The request exceeds the configured model context budget. Nothing was truncated; your canvas has been kept.'
  if (['invalid_model_json', 'invalid_plan_schema', 'invalid_plan_expansion', 'invalid_process_graph'].includes(code || '')) return 'The generated process did not pass validation. Your current canvas has been kept.'
  if (code === 'provider_not_configured') return 'Process generation is not configured. Please contact your administrator.'
  if (code === 'provider_timeout') return 'The generation request timed out. Please try again.'
  if (code === 'provider_rate_limit') return 'The generation service is busy. Please try again later.'
  if (code === 'provider_authentication') return 'The generation service is unavailable. Please contact your administrator.'
  if (code === 'provider_connection') return 'Cannot connect to the generation service. Check the backend network connection and configured API endpoint.'
  if (code === 'provider_service_error') return 'The generation API returned an error. Check the backend log and the API model permissions or quota.'
  if (code === 'provider_error') return 'The generation request failed. Check the backend log for the error type.'
  if (code?.startsWith('provider_')) return 'The generation service is temporarily unavailable. Please try again.'
  return 'The process could not be generated. Please try again.'
}

function safeName(value: string) {
  return value.replace(/\.(gv|dot|bpmn)$/i, '').replace(/[_-]+/g, ' ').trim() || 'ibpm-process'
}

function downloadBlob(content: BlobPart, type: string, filename: string) {
  const url = URL.createObjectURL(new Blob([content], { type }))
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = filename
  anchor.click()
  URL.revokeObjectURL(url)
}

function readFileText(file: File): Promise<string> {
  if (typeof file.text === 'function') return file.text()
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result || ''))
    reader.onerror = () => reject(new Error('The selected file could not be read.'))
    reader.readAsText(file, 'utf-8')
  })
}

export default function App({ workbench = workbenchRepository }: AppProps) {
  const account = useAccount()
  const [saveOpen, setSaveOpen] = useState(false)
  const [saveTitle, setSaveTitle] = useState('')
  const [saveDescription, setSaveDescription] = useState('')
  const [saving, setSaving] = useState(false)
  const [saveError, setSaveError] = useState('')
  const [invalidSaveTitle, setInvalidSaveTitle] = useState(false)
  const [page, setPage] = useState<'workspace' | 'library'>(() => window.location.hash === '#/library' ? 'library' : 'workspace')
  const libraryActive = page === 'library'
  const previousPage = useRef(page)
  useEffect(() => {
    const navigate = () => setPage(window.location.hash === '#/library' ? 'library' : 'workspace')
    window.addEventListener('hashchange', navigate)
    return () => window.removeEventListener('hashchange', navigate)
  }, [])
  useEffect(() => {
    if (previousPage.current === page) return
    previousPage.current = page
    const heading = document.querySelector<HTMLElement>(libraryActive ? '#process-library-heading' : '.canvas-panel h1')
    heading?.setAttribute('tabindex', '-1')
    heading?.focus({ preventScroll: true })
  }, [page, libraryActive])
  const experimental = import.meta.env.VITE_GENERATION_EXPERIMENT === 'true'
  const offlineImport = import.meta.env.VITE_OFFLINE_GENERATION_IMPORT === 'true'
  const canvasRef = useRef<BpmnCanvasHandle>(null)
  const searchRequestRef = useRef(0)
  const generationInFlightRef = useRef(false)
  const gridRef = useRef<HTMLDivElement>(null)
  const canvasPanelRef = useRef<HTMLElement>(null)
  const fileRef = useRef<HTMLInputElement>(null)
  const [xml, setXml] = useState<string | null>(null)
  const [canvasKey, setCanvasKey] = useState(0)
  const [history, setHistory] = useState({ canUndo: false, canRedo: false })
  const [artifact, setArtifact] = useState<ProcessModelDetail | null>(null)
  const [fallbackPreview, setFallbackPreview] = useState<ProcessModelDetail | null>(null)
  const [phase, setPhase] = useState<ConversationPhase>('empty')
  const [dirty, setDirty] = useState(false)
  const [selected, setSelected] = useState<SelectedElement[]>([])
  const [selectedLabel, setSelectedLabel] = useState('')
  const [inspectorOpen, setInspectorOpen] = useState(false)
  const [leftWidth, setLeftWidth] = useState(DEFAULT_TOOL_PANEL_WIDTH)
  const [leftCollapsed, setLeftCollapsed] = useState(false)
  const [assistantWidth, setAssistantWidth] = useState(preferredAssistantWidth)
  useEffect(() => {
    let previousDefault = preferredAssistantWidth()
    const resize = () => {
      const nextDefault = preferredAssistantWidth()
      const previous = previousDefault
      setAssistantWidth(width => width === previous ? nextDefault : width)
      previousDefault = nextDefault
    }
    window.addEventListener('resize', resize)
    return () => window.removeEventListener('resize', resize)
  }, [])
  const [assistantCollapsed, setAssistantCollapsed] = useState(false)
  const [input, setInput] = useState('')
  const [assistantMode, setAssistantMode] = useState<AssistantStrategy>(experimental || offlineImport ? 'generation_only' : 'recommendation_first')
  const [error, setError] = useState('')
  const [notice, updateNotice] = useState<{ text: string; tone: 'success' | 'warning' } | null>(null)
  const noticeTimeout = useRef<number | undefined>(undefined)
  const replacement = useRef<((confirmed: boolean) => void) | null>(null)
  const [confirmOpen, setConfirmOpen] = useState(false)
  useEffect(() => () => {
    window.clearTimeout(noticeTimeout.current)
    replacement.current?.(false)
  }, [])

  function setNotice(text: string, tone: 'success' | 'warning' = 'warning') {
    window.clearTimeout(noticeTimeout.current)
    updateNotice(text ? { text, tone } : null)
    if (text && tone === 'success') {
      noticeTimeout.current = window.setTimeout(() => updateNotice(null), 4000)
    }
  }
  const [loading, setLoading] = useState(false)
  const [generationPending, setGenerationPending] = useState(false)
  const [mobilePanel, setMobilePanel] = useState<'tools' | 'canvas' | 'session'>('canvas')
  const [messages, setMessages] = useState<SessionMessage[]>(() => [
    message('assistant', 'Describe the business process you need.'),
  ])

  useEffect(() => {
    const warn = (event: BeforeUnloadEvent) => {
      if (!dirty) return
      event.preventDefault()
      event.returnValue = ''
    }
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [dirty])

  useEffect(() => {
    if (fallbackPreview && leftWidth === DEFAULT_TOOL_PANEL_WIDTH) {
      setLeftWidth(DEFAULT_PROCESS_INFO_WIDTH)
    }
  }, [fallbackPreview, leftWidth])

  const append = (role: SessionMessage['role'], content: string, generationQuery?: string) => {
    setMessages((current) => [...current, { ...message(role, content), generationQuery }])
  }

  const loadEditable = (detail: ProcessModelDetail, keepModeler = false) => {
    const nextXml = detail.editor_representation?.content
    if (!nextXml) return false
    setArtifact(detail)
    setFallbackPreview(null)
    setXml(nextXml)
    setHistory({ canUndo: false, canRedo: false })
    if (!keepModeler) setCanvasKey((value) => value + 1)
    setDirty(false)
    setSelected([])
    setSelectedLabel('')
    setInspectorOpen(false)
    setPhase('result_ready')
    setNotice('')
    setMobilePanel('canvas')
    return true
  }

  function confirmReplacement(): Promise<boolean> {
    if (replacement.current) return Promise.resolve(false)
    return new Promise(resolve => {
      replacement.current = resolve
      setConfirmOpen(true)
    })
  }

  function finishReplacement(confirmed: boolean) {
    const resolve = replacement.current
    replacement.current = null
    setConfirmOpen(false)
    resolve?.(confirmed)
  }

  async function runSearch(requestedQuery: string) {
    if (offlineImport) { setError('This offline review workspace does not call models or recommendations. Import a saved response.json from the server.'); return }
    if (generationInFlightRef.current) return
    const query = requestedQuery.trim()
    if (!query) {
      setError('Describe the business process you need before sending.')
      return
    }
    const requestId = ++searchRequestRef.current
    append('user', query)
    setInput('')
    setError('')
    setLoading(true)
    setPhase('searching')
    setNotice('')
    try {
      const response = await workbench.assist({
        query,
        intent: 'discover',
        strategy: 'recommendation_first',
        selectedElementIds: [],
        sessionMessages: messages,
        topK: 1,
      })
      if (requestId !== searchRequestRef.current) return
      if (response.status === 'recommendation_unavailable') {
        setPhase('request_failed')
        setInput(query)
        setError('Recommendation is temporarily unavailable. Retry when the service is ready.')
        return
      }
      if (response.candidates.length === 0) {
        setPhase('no_match')
        append('assistant', RECOMMENDATION_EMPTY, query)
        return
      }
      const candidate = response.candidates[0]
      setPhase('result_ready')
      if (dirty && !await confirmReplacement()) return
      if (requestId !== searchRequestRef.current) return
      const detail = candidate.snapshot_id
        ? await workbench.getProcessModel(candidate.process_id, candidate.version_id || undefined, candidate.snapshot_id)
        : candidate.version_id
        ? await workbench.getProcessModel(candidate.process_id, candidate.version_id)
        : await workbench.getProcessModel(candidate.process_id)
      if (requestId !== searchRequestRef.current) return
      if (detail.editor_representation?.content && detail.conversion?.status !== 'failed') {
        const replaceXml = canvasRef.current?.replaceXml
        if (replaceXml) await replaceXml(detail.editor_representation.content)
        else await validateGeneratedBpmn(detail.editor_representation.content)
        if (requestId !== searchRequestRef.current) return
        loadEditable(detail, Boolean(replaceXml))
        append('assistant', RECOMMENDATION_SUCCESS, query)
      } else {
        setPhase('conversion_failed')
        append('assistant', 'The reference process could not be loaded. Your canvas is unchanged. You can switch to Generate.', query)
      }
    } catch {
      if (requestId !== searchRequestRef.current) return
      setInput(query)
      setPhase('request_failed')
      setError('The reference process could not be loaded. Your canvas is unchanged. Try again later.')
    } finally {
      if (requestId === searchRequestRef.current) setLoading(false)
    }
  }

  async function generateNewProcess(requestedQuery: string, recordPrompt = false, switchMode = false) {
    if (offlineImport) { setError('Generate the requirement in the container, then use Import to open its response.json here. No model request was sent.'); return }
    const query = requestedQuery.trim()
    if (!query) {
      setError('Describe the process you want to generate first.')
      return
    }
    if (generationInFlightRef.current || (dirty && !await confirmReplacement())) return
    if (switchMode) setAssistantMode('generation_only')
    generationInFlightRef.current = true
    searchRequestRef.current += 1
    setGenerationPending(true)
    setLoading(true)
    setError('')
    try {
      const response = await workbench.optimize({
        query,
        explicitUserAction: true,
        sessionMessages: [],
      })
      const generatedBpmn = response.suggestion?.editor_representation?.format === 'bpmn_xml'
        ? response.suggestion.editor_representation.content
        : response.suggestion?.format === 'bpmn_xml'
          ? response.suggestion.content
          : null
      if (
        response.status === 'generated' &&
        generatedBpmn
      ) {
        const replaceXml = canvasRef.current?.replaceXml
        if (replaceXml) await replaceXml(generatedBpmn)
        else await validateGeneratedBpmn(generatedBpmn)
        const generatedDetail: ProcessModelDetail = {
          process_id: `${response.suggestion?.provenance.model || 'generated-process'}.bpmn`,
          notation: 'bpmn',
          notation_confidence: 1,
          source_representation: { format: 'bpmn_xml', content: generatedBpmn },
          editor_representation: { format: 'bpmn_xml', content: generatedBpmn },
          capabilities: {
            preview: true,
            edit: true,
            export: ['bpmn_xml'],
            visual_export: ['svg', 'png'],
            source_export: ['bpmn_xml'],
          },
          checksum_sha256: 'generated-process',
          source_immutable: true,
        }
        if (!loadEditable(generatedDetail, Boolean(replaceXml))) throw new Error('The generated BPMN could not be loaded.')
        if (recordPrompt) {
          append('user', query)
          setInput('')
        }
        append('assistant', 'Generated process loaded')
        if (response.suggestion?.graph?.metadata?.provenance?.requires_clarification === true) {
          append('assistant', 'Some relationships need clarification. Review the marked steps in the canvas.')
        }
      } else if (response.status === 'generation_not_configured') {
        setError(generationError(response.error_code || 'provider_not_configured'))
      } else {
        setError(generationError(response.error_code))
      }
    } catch (reason) {
      setError(reason instanceof Error && reason.message.includes('import')
        ? 'The generated process could not be opened. Please try again.'
        : 'The process could not be generated. Please try again.')
    } finally {
      generationInFlightRef.current = false
      setGenerationPending(false)
      setLoading(false)
    }
  }

  async function openLibraryProcess(detail: ProcessModelDetail) {
    if (generationInFlightRef.current || (dirty && !await confirmReplacement())) return
    const nextXml = detail.editor_representation?.content
    if (!nextXml) throw new Error('BPMN is unavailable for this process.')
    try {
      const replaceXml = canvasRef.current?.replaceXml
      if (replaceXml) await replaceXml(nextXml)
      else await validateGeneratedBpmn(nextXml)
      searchRequestRef.current += 1
      loadEditable(detail, Boolean(replaceXml))
      setError('')
      window.location.hash = '#/workspace'
    } catch {
      throw new Error('The library process could not be opened. Your canvas has been kept.')
    }
  }

  function submitSearch(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (assistantMode === 'generation_only') void generateNewProcess(input, true)
    else void runSearch(input)
  }

  const openImportPicker = () => {
    if (generationInFlightRef.current) return
    fileRef.current?.click()
  }

  const importFile = async (file: File) => {
    if (generationInFlightRef.current) return
    setError('')
    if (!/\.(dot|gv|bpmn|json)$/i.test(file.name)) {
      setError('Choose a single .bpmn, .dot, .gv or generation response.json file.')
      return
    }
    if (file.size > 2_000_000) {
      setError('The selected file must not exceed 2 MB.')
      return
    }
    if (offlineImport && /\.(gv|dot)$/i.test(file.name)) {
      setError('Offline review accepts response.json or BPMN. Use the configured backend workspace for DOT conversion.')
      return
    }
    generationInFlightRef.current = true
    searchRequestRef.current += 1
    setGenerationPending(true)
    setLoading(true)
    try {
      const content = await readFileText(file)
      if (/\.json$/i.test(file.name)) {
        const response = parseGenerationResult(content)
        if (response.status !== 'generated') {
          setError(generationError(response.error_code))
          return
        }
        if (dirty && !await confirmReplacement()) return
        const suggestion = response.suggestion!
        const nextXml = suggestion.editor_representation?.format === 'bpmn_xml'
          ? suggestion.editor_representation.content : suggestion.content!
        const xmlChecksum = await sha256Text(nextXml)
        const replaceXml = canvasRef.current?.replaceXml
        if (replaceXml) await replaceXml(nextXml)
        else await validateGeneratedBpmn(nextXml)
        loadEditable({
          process_id: `${suggestion.provenance.model}.bpmn`, notation: 'bpmn', notation_confidence: 1,
          source_representation: { format: 'bpmn_xml', content: nextXml },
          editor_representation: { format: 'bpmn_xml', content: nextXml },
          capabilities: { preview: true, edit: true, export: ['bpmn_xml'], visual_export: ['svg', 'png'], source_export: ['bpmn_xml'] },
          checksum_sha256: xmlChecksum, source_immutable: true,
        }, Boolean(replaceXml))
        append('assistant', 'Generated process loaded')
        if (response.suggestion?.graph?.metadata?.provenance?.requires_clarification === true) {
          append('assistant', 'Some relationships need clarification. Review the marked steps in the canvas.')
        }
        return
      }
      if (dirty && !await confirmReplacement()) return
      if (/\.bpmn$/i.test(file.name)) {
        await validateGeneratedBpmn(content, true)
        const checksum = await sha256Text(content)
        loadEditable({
          process_id: file.name,
          notation: 'bpmn',
          notation_confidence: 1,
          source_representation: { format: 'bpmn_xml', content },
          editor_representation: { format: 'bpmn_xml', content },
          capabilities: { preview: true, edit: true, export: ['bpmn_xml'], visual_export: ['svg', 'png'], source_export: ['bpmn_xml'] },
          checksum_sha256: checksum,
          source_immutable: true,
        })
        append('system', 'The imported BPMN process has been opened in the canvas.')
        return
      }
      const converted = await workbench.convertDot(file.name, content)
      if (converted.conversion.status !== 'passed' || !converted.editor_representation) {
        setPhase('conversion_failed')
        const issue = converted.conversion.issues[0]
        append('system', `Import failed: ${issue?.message || 'The DOT file could not be converted.'}`)
        return
      }
      const detail: ProcessModelDetail = {
        process_id: file.name,
        notation: 'workflow_graph',
        notation_confidence: 1,
        source_representation: converted.source_representation,
        preview_representation: converted.source_representation,
        editor_representation: converted.editor_representation,
        conversion: converted.conversion,
        capabilities: {
          preview: true,
          edit: true,
          export: ['bpmn_xml', 'dot'],
          visual_export: ['svg', 'png'],
          source_export: ['bpmn_xml', 'dot'],
        },
        checksum_sha256: converted.conversion.source_checksum,
        source_immutable: true,
      }
      loadEditable(detail)
      append('system', 'The imported DOT process has been converted and opened in the canvas.')
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'The DOT/GV file could not be imported.')
    } finally {
      generationInFlightRef.current = false
      setGenerationPending(false)
      setLoading(false)
      if (fileRef.current) fileRef.current.value = ''
    }
  }

  const exportBpmn = async () => {
    try {
      const current = await canvasRef.current?.saveXml()
      if (!current) throw new Error('No editable process is open.')
      downloadBlob(current, 'application/xml;charset=utf-8', `${safeName(artifact?.process_id || 'process')}.bpmn`)
      setNotice('The latest editable BPMN file was downloaded.', 'success')
    } catch (reason) { setNotice(reason instanceof Error ? reason.message : 'BPMN export failed.') }
  }

  const exportSvg = async () => {
    try {
      const svg = await canvasRef.current?.saveSvg()
      if (!svg) throw new Error('No editable process is open.')
      downloadBlob(svg, 'image/svg+xml;charset=utf-8', `${safeName(artifact?.process_id || 'process')}.svg`)
      setNotice('The current canvas was downloaded as SVG.', 'success')
    } catch (reason) { setNotice(reason instanceof Error ? reason.message : 'SVG export failed.') }
  }

  const exportPng = async () => {
    try {
      const svg = await canvasRef.current?.saveSvg()
      if (!svg) throw new Error('No editable process is open.')
      const url = URL.createObjectURL(new Blob([svg], { type: 'image/svg+xml' }))
      const image = new Image()
      await new Promise<void>((resolve, reject) => {
        image.onload = () => resolve()
        image.onerror = () => reject(new Error('PNG conversion failed.'))
        image.src = url
      })
      const canvas = document.createElement('canvas')
      canvas.width = Math.max(image.naturalWidth * 2, 1200)
      canvas.height = Math.max(image.naturalHeight * 2, 800)
      const context = canvas.getContext('2d')
      if (!context) throw new Error('PNG conversion is not supported by this browser.')
      context.fillStyle = '#ffffff'
      context.fillRect(0, 0, canvas.width, canvas.height)
      context.drawImage(image, 0, 0, canvas.width, canvas.height)
      URL.revokeObjectURL(url)
      const blob = await new Promise<Blob>((resolve, reject) => canvas.toBlob((value) => value ? resolve(value) : reject(new Error('PNG conversion failed.')), 'image/png'))
      downloadBlob(blob, 'image/png', `${safeName(artifact?.process_id || 'process')}.png`)
      setNotice('The current canvas was downloaded as a 2× PNG.', 'success')
    } catch (reason) { setNotice(reason instanceof Error ? reason.message : 'PNG export failed.') }
  }

  const exportOriginal = () => {
    if (!artifact) return
    if (artifact.source_representation.format === 'bpmn_xml') {
      downloadBlob(artifact.source_representation.content, 'application/xml;charset=utf-8', `${safeName(artifact.process_id)}.bpmn`)
      setNotice('The exact original BPMN source was downloaded.', 'success')
      return
    }
    const extension = artifact.process_id.toLowerCase().endsWith('.dot') ? 'dot' : 'gv'
    downloadBlob(artifact.source_representation.content, 'text/vnd.graphviz;charset=utf-8', `${safeName(artifact.process_id)}.${extension}`)
    setNotice('The exact original DOT/GV source was downloaded.', 'success')
  }

  const status = dirty ? 'Edited · not saved' : xml ? 'Converted · ready to edit' : fallbackPreview ? 'Read-only preview' : 'No process open'
  async function savePrivate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setSaveError('')
    const title = saveTitle.trim()
    setInvalidSaveTitle(!title)
    if (!title) {
      event.currentTarget.querySelector<HTMLElement>('#private-title')?.focus()
      return
    }
    setSaving(true)
    try {
      const content = await canvasRef.current?.saveXml()
      if (!content) throw new Error('The current canvas cannot be saved.')
      const result = await workbench.publish({ format: 'bpmn_xml', notation: 'bpmn', content,
        title, description: saveDescription.trim(), create_new_version: true,
        ...(artifact?.library_id ? { source_process_id: artifact.process_id, source_version_id: artifact.version_id || artifact.snapshot_id || undefined } : {}) })
      const saved = await workbench.getProcessModel(result.process_id, result.version_id || undefined)
      const message = account.user?.imports_enabled === false ? 'Saved to My processes.' : 'Saved to your processes. Not yet indexed for search.'
      setArtifact(saved); setDirty(false); setSaveOpen(false); setNotice(message, 'success')
    } catch (reason) { setSaveError(reason instanceof Error ? reason.message : 'Could not save. Try again.') }
    finally { setSaving(false) }
  }
  const hasToolPanel = Boolean(xml || fallbackPreview)
  const displayedMobilePanel = !hasToolPanel && mobilePanel === 'tools' ? 'canvas' : mobilePanel
  const mobilePanels = hasToolPanel
    ? (['tools', 'canvas', 'session'] as const)
    : (['canvas', 'session'] as const)
  const getAvailableLeftWidth = useCallback(() => {
    const gridWidth = gridRef.current?.getBoundingClientRect().width
    if (!gridWidth || window.innerWidth <= 1080) return Math.max(leftWidth, DEFAULT_PROCESS_INFO_WIDTH)
    const visibleAssistantWidth = assistantCollapsed ? 0 : assistantWidth
    return Math.min(fallbackPreview ? 400 : 176, gridWidth - visibleAssistantWidth - MIN_CANVAS_WIDTH - (DIVIDER_WIDTH * 2))
  }, [assistantCollapsed, assistantWidth, leftWidth, fallbackPreview])
  const getAvailableAssistantWidth = useCallback(() => {
    const gridWidth = gridRef.current?.getBoundingClientRect().width
    if (!gridWidth || window.innerWidth <= 1080) return Math.max(assistantWidth, preferredAssistantWidth())
    const visibleLeftWidth = hasToolPanel && !leftCollapsed ? leftWidth : 0
    const dividerCount = hasToolPanel ? 2 : 1
    return gridWidth - visibleLeftWidth - MIN_CANVAS_WIDTH - (DIVIDER_WIDTH * dividerCount)
  }, [hasToolPanel, leftCollapsed, leftWidth, assistantWidth])
  const gridStyle = {
    '--left-width': `${leftCollapsed ? 0 : leftWidth}px`,
    '--assistant-width': `${assistantCollapsed ? 0 : assistantWidth}px`,
  } as CSSProperties

  return <main className={`workbench-shell${libraryActive ? ' is-library' : ''}`}>
    <header className="workbench-topbar">
      <div className="workbench-brand"><img className="brand-logo" src="/branding/ibpm-logo.png" alt="iBPM" /><div><small>{offlineImport ? 'Offline generation review · Import response.json' : experimental ? 'Experimental generation · Review required' : 'Process recommendation and modeling workspace'}</small></div></div>
      <div className="workbench-actions">
        <ControlHint text={libraryActive ? 'Go back to the process canvas. Your current draft is kept.' : 'Browse your processes and public examples.'}><button type="button" className={`library-navigation${libraryActive ? ' library-back' : ''}`} onClick={() => { window.location.hash = libraryActive ? '#/workspace' : '#/library' }}>
          <svg viewBox="0 0 24 24" aria-hidden="true">{libraryActive ? <path d="m11 5-7 7 7 7M4 12h16" /> : <path d="M3 8V6a2 2 0 0 1 2-2h5l3 3h6a2 2 0 0 1 2 2v1M3 8h18l-2 10H5Z" />}</svg>
          {libraryActive ? 'Back' : 'Process Library'}
        </button></ControlHint>
        {!libraryActive && <ControlHint text="Open a file on the canvas for editing. This does not save it to your library."><button className="primary-button" type="button" onClick={openImportPicker} disabled={generationPending}>Import</button></ControlHint>}
        <input ref={fileRef} className="visually-hidden" type="file" accept=".bpmn,.dot,.gv,.json,application/json,text/vnd.graphviz" onChange={(event) => { const file = event.target.files?.[0]; event.target.value = ''; if (file) void importFile(file) }} />
        <AccountMenu />
      </div>
    </header>
    {confirmOpen && <ProcessConfirmation heading="Replace unsaved process?"
      message="Replacing the current process will discard any unsaved changes."
      confirmLabel="Replace process" cancelLabel="Keep editing"
      onCancel={() => finishReplacement(false)} onConfirm={() => finishReplacement(true)} />}
    {saveOpen && <div className="account-save-backdrop"><section className="account-card" role="dialog" aria-modal="true" aria-labelledby="private-save-heading">
      <h2 id="private-save-heading">Save to my processes</h2><p>Save a private copy to your process library.</p>
      <form onSubmit={savePrivate} noValidate>
        <label htmlFor="private-title">Process name</label>
        <input id="private-title" value={saveTitle} onChange={e => { setSaveTitle(e.target.value); setInvalidSaveTitle(false) }} required maxLength={200}
          aria-invalid={invalidSaveTitle || undefined} aria-describedby={invalidSaveTitle ? 'private-title-error' : undefined} />
        {invalidSaveTitle && <p id="private-title-error" className="account-field-error" role="alert">Enter a process name.</p>}
        <label htmlFor="private-description">Description (optional)</label>
        <textarea id="private-description" value={saveDescription} onChange={e => setSaveDescription(e.target.value)} maxLength={4000} rows={3} />
        {saveError && <p className="account-error" role="alert">{saveError}</p>}<button className="account-primary" disabled={saving}>{saving ? 'Saving…' : 'Save private process'}</button>
        <button type="button" className="account-switch" disabled={saving} onClick={() => setSaveOpen(false)}>Cancel</button></form></section></div>}
    {libraryActive && <ProcessLibraryPage onOpen={(detail) => openLibraryProcess(detail)} />}
    <nav className="mobile-tabs" aria-label="Workspace panels" hidden={libraryActive}>
      {mobilePanels.map((panel) => <button className={displayedMobilePanel === panel ? 'active' : ''} type="button" key={panel} onClick={() => setMobilePanel(panel)}>{panel === 'tools' ? 'Tools' : panel === 'canvas' ? 'Canvas' : 'Assistant'}</button>)}
    </nav>
    <div ref={gridRef} hidden={libraryActive} className={`workbench-grid ${hasToolPanel ? 'has-tool-panel' : 'no-tool-panel'} ${fallbackPreview ? 'has-process-info' : ''}`} style={gridStyle}>
      {hasToolPanel && <div className={`left-panel-slot ${displayedMobilePanel === 'tools' ? 'mobile-visible' : ''}`} inert={generationPending}>
        {xml ? <WorkbenchPalette
          selected={selected}
          selectedLabel={selectedLabel}
          inspectorOpen={inspectorOpen}
          onSelectedLabelChange={setSelectedLabel}
          onInspectorClose={() => setInspectorOpen(false)}
          onCreate={(type, event) => canvasRef.current?.startCreate(type, event)}
          onActivateTool={(tool, event) => {
            if (tool === 'hand') canvasRef.current?.activateHand(event)
            if (tool === 'lasso') canvasRef.current?.activateLasso(event)
            if (tool === 'space') canvasRef.current?.activateSpace(event)
            if (tool === 'connect') canvasRef.current?.activateGlobalConnect(event)
          }}
          onRename={() => { canvasRef.current?.renameSelected(selectedLabel); setDirty(true); setPhase('editing') }}
          onDelete={() => { canvasRef.current?.deleteSelected(); setDirty(true); setPhase('editing') }}
        /> : <ProcessInfoPanel artifact={fallbackPreview!} />}
      </div>}
      {hasToolPanel && <ResizableDivider
        side="left"
        label="Resize modeling tools and canvas panels"
        panelLabel="modeling tools"
        value={leftWidth}
        defaultValue={fallbackPreview ? DEFAULT_PROCESS_INFO_WIDTH : DEFAULT_TOOL_PANEL_WIDTH}
        minValue={fallbackPreview ? 200 : MIN_TOOL_PANEL_WIDTH}
        collapsed={leftCollapsed}
        getAvailableMax={getAvailableLeftWidth}
        onChange={setLeftWidth}
        onCollapsedChange={setLeftCollapsed}
      />}
      <section ref={canvasPanelRef} className={`canvas-panel ${displayedMobilePanel === 'canvas' ? 'mobile-visible' : ''}`} inert={generationPending}>
        {fallbackPreview ? <DotPreview artifact={fallbackPreview} onClose={() => setFallbackPreview(null)} /> : xml ? <>
          <div className="canvas-heading">
            <div className="canvas-heading-copy">
              <h1>Process Canvas</h1>
              <span className={`draft-status ${dirty ? 'dirty' : 'idle'}`}>{status}</span>
            </div>
            <div className="canvas-controls" role="toolbar" aria-label="Canvas actions">
              <button className="history-button" type="button" aria-label="Undo" title="Undo" disabled={!history.canUndo} onClick={() => canvasRef.current?.undo()}><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false"><path d="M3 7v6h6" /><path d="M21 17a9 9 0 0 0-15.5-6.5L3 13" /></svg></button>
              <button className="history-button" type="button" aria-label="Redo" title="Redo" disabled={!history.canRedo} onClick={() => canvasRef.current?.redo()}><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false"><path d="M21 7v6h-6" /><path d="M3 17a9 9 0 0 1 15.5-6.5L21 13" /></svg></button>
              <button type="button" onClick={() => canvasRef.current?.fitViewport()} aria-label="Fit canvas">Fit</button>
              <span className="control-divider" aria-hidden="true" />
              <button type="button" onClick={() => canvasRef.current?.zoomOut()} aria-label="Zoom out">−</button>
              <button type="button" onClick={() => canvasRef.current?.zoomIn()} aria-label="Zoom in">+</button>
              {account.user && <ControlHint text="Save the current canvas as a new private process. The original stays unchanged."><button type="button" onClick={() => { setSaveTitle(artifact?.title || 'My processes'); setSaveDescription(artifact?.version_id && artifact.library_id ? artifact.description ?? '' : ''); setSaveError(''); setInvalidSaveTitle(false); setSaveOpen(true) }}>Save to my processes</button></ControlHint>}
              <details className="export-menu">
                <summary>
                  <span>Export</span>
                  <svg aria-hidden="true" viewBox="0 0 12 12"><path d="m3 4.5 3 3 3-3" /></svg>
                </summary>
                <div aria-label="Export process">
                  <button type="button" aria-label="Download SVG" onClick={() => void exportSvg()}>SVG</button>
                  <button type="button" aria-label="Download PNG" onClick={() => void exportPng()}>PNG</button>
                  <button type="button" aria-label="Download BPMN" onClick={() => void exportBpmn()}>BPMN</button>
                  <button type="button" aria-label={artifact?.notation === 'bpmn' ? 'Download original BPMN' : 'Download original GV'} onClick={exportOriginal}>DOT</button>
                </div>
              </details>
            </div>
          </div>
          <div className="canvas-wrap">
            <BpmnCanvas
              key={canvasKey}
              ref={canvasRef}
              onHistoryChange={setHistory}
              allowImportWarnings={artifact?.notation === 'bpmn'}
              xml={xml}
              onXmlChange={(nextXml) => { setXml(nextXml); setDirty(true); setPhase('editing') }}
              onSelectionChange={(elements) => {
                setSelected(elements)
                setSelectedLabel(elements.length === 1 ? elements[0].label || '' : '')
                setInspectorOpen(false)
              }}
              onElementContextMenu={(element) => {
                setSelected([element])
                setSelectedLabel(element.label || '')
                setInspectorOpen(true)
              }}
              onError={setNotice}
            />
            <div className="canvas-selection-hint" role="status">{selected.length ? `${selected.length} element(s) selected.` : 'Select an element to edit it. Press Escape to cancel placement.'}</div>
            {notice && <div className={`canvas-notice ${notice.tone}`} role={notice.tone === 'success' ? 'status' : 'alert'}>{notice.text}</div>}
          </div>
        </> : <section className="canvas-empty"><img className="empty-logo" src="/branding/ibpm-logo.png" alt="iBPM" /><h1>{offlineImport ? 'Open a generated process' : 'Find a process to begin'}</h1><p>{offlineImport ? 'Generate a requirement in the container, download response.json, then choose Import. Review, edit and export the process here without a model connection.' : 'Describe the workflow you need. iBPM will find a repository process and open an editable canvas.'}</p></section>}
      </section>
      <ResizableDivider
        side="right"
        label="Resize canvas and assistant panels"
        panelLabel="process assistant"
        value={assistantWidth}
        defaultValue={preferredAssistantWidth()}
        minValue={MIN_ASSISTANT_WIDTH}
        collapsed={assistantCollapsed}
        getAvailableMax={getAvailableAssistantWidth}
        onChange={setAssistantWidth}
        onCollapsedChange={setAssistantCollapsed}
      />
      <div className={`assistant-panel-slot ${displayedMobilePanel === 'session' ? 'mobile-visible' : ''}`}><AssistantPanel messages={messages} phase={phase} input={input} mode={assistantMode} loading={loading} error={error} conversion={artifact?.conversion ?? null} examples={experimental ? EXPERIMENT_EXAMPLES : EXAMPLES} onModeChange={setAssistantMode} onInputChange={setInput} onSubmit={submitSearch} onExample={(value) => { if (assistantMode === 'generation_only') void generateNewProcess(value, true); else void runSearch(value) }} onGenerate={(query) => { void generateNewProcess(query, false, true) }} /></div>
    </div>
  </main>
}
