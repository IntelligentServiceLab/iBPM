import { useEffect, useRef, useState, type KeyboardEvent, type PointerEvent } from 'react'

interface ResizableDividerProps {
  side: 'left' | 'right'
  label: string
  panelLabel: string
  value: number
  defaultValue: number
  minValue: number
  collapsed: boolean
  getAvailableMax: () => number
  onChange: (value: number) => void
  onCollapsedChange: (collapsed: boolean) => void
}

const KEYBOARD_STEP = 16
const COLLAPSE_SNAP_DISTANCE = 32

export default function ResizableDivider({
  side, label, panelLabel, value, defaultValue, minValue, collapsed,
  getAvailableMax, onChange, onCollapsedChange,
}: ResizableDividerProps) {
  const dragRef = useRef<{ pointerId: number; startX: number; startValue: number } | null>(null)
  const [dragging, setDragging] = useState(false)

  const effectiveMax = () => Math.max(0, getAvailableMax())
  const clamp = (nextValue: number) => Math.round(Math.min(effectiveMax(), Math.max(minValue, nextValue)))
  const restoreValue = () => clamp(Math.max(minValue, value || defaultValue))
  const update = (nextValue: number) => {
    if (nextValue <= COLLAPSE_SNAP_DISTANCE) {
      onCollapsedChange(true)
      return
    }
    onCollapsedChange(false)
    onChange(clamp(nextValue))
  }
  const toggleCollapsed = () => {
    if (collapsed) {
      onChange(restoreValue())
      onCollapsedChange(false)
    } else {
      onCollapsedChange(true)
    }
  }

  useEffect(() => {
    const keepWithinAvailableSpace = () => {
      const width = clamp(value)
      if (!collapsed && width !== value) onChange(width)
    }
    keepWithinAvailableSpace()
    window.addEventListener('resize', keepWithinAvailableSpace)
    return () => window.removeEventListener('resize', keepWithinAvailableSpace)
  // The resize listener must use the current layout measurements and value.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [value, minValue, collapsed, getAvailableMax, onChange])

  useEffect(() => () => document.body.classList.remove('is-resizing-panels'), [])

  const handlePointerDown = (event: PointerEvent<HTMLDivElement>) => {
    dragRef.current = { pointerId: event.pointerId, startX: event.clientX, startValue: collapsed ? 0 : value }
    event.currentTarget.setPointerCapture?.(event.pointerId)
    document.body.classList.add('is-resizing-panels')
    setDragging(true)
    event.preventDefault()
  }

  const handlePointerMove = (event: PointerEvent<HTMLDivElement>) => {
    const drag = dragRef.current
    if (!drag || drag.pointerId !== event.pointerId) return
    const delta = event.clientX - drag.startX
    update(drag.startValue + (side === 'left' ? delta : -delta))
  }

  const finishDrag = (event: PointerEvent<HTMLDivElement>) => {
    if (dragRef.current?.pointerId !== event.pointerId) return
    dragRef.current = null
    event.currentTarget.releasePointerCapture?.(event.pointerId)
    document.body.classList.remove('is-resizing-panels')
    setDragging(false)
  }

  const handleKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key === 'Enter' || event.key === ' ') {
      event.preventDefault()
      toggleCollapsed()
      return
    }
    let nextValue: number | null = null
    const currentValue = collapsed ? 0 : value
    if (event.key === 'ArrowLeft') nextValue = currentValue + (side === 'left' ? -KEYBOARD_STEP : KEYBOARD_STEP)
    if (event.key === 'ArrowRight') nextValue = currentValue + (side === 'left' ? KEYBOARD_STEP : -KEYBOARD_STEP)
    if (collapsed && nextValue && nextValue > 0) nextValue = minValue
    if (event.key === 'Home') {
      event.preventDefault()
      onCollapsedChange(true)
      return
    }
    if (event.key === 'End') nextValue = effectiveMax()
    if (nextValue === null) return
    event.preventDefault()
    update(nextValue)
  }

  const arrowPointsRight = side === 'left' ? collapsed : !collapsed
  return <div className={`workspace-divider workspace-divider-${side} ${collapsed ? 'is-collapsed' : ''}`}>
    <div
      className={`workspace-resizer ${dragging ? 'is-dragging' : ''}`}
      role="separator"
      aria-label={label}
      aria-orientation="vertical"
      aria-valuemin={0}
      aria-valuemax={Math.round(effectiveMax())}
      aria-valuenow={collapsed ? 0 : Math.round(value)}
      tabIndex={0}
      onDoubleClick={() => { onChange(clamp(defaultValue)); onCollapsedChange(false) }}
      onKeyDown={handleKeyDown}
      onPointerDown={handlePointerDown}
      onPointerMove={handlePointerMove}
      onPointerUp={finishDrag}
      onPointerCancel={finishDrag}
    ><span aria-hidden="true" /></div>
    <button
      className="divider-toggle"
      type="button"
      aria-label={`${collapsed ? 'Expand' : 'Collapse'} ${panelLabel}`}
      aria-expanded={!collapsed}
      onClick={toggleCollapsed}
    ><svg aria-hidden="true" viewBox="0 0 12 12"><path d={arrowPointsRight ? 'm4 2 4 4-4 4' : 'm8 2-4 4 4 4'} /></svg></button>
  </div>
}
