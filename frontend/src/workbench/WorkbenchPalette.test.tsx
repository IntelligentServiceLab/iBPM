import { fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import WorkbenchPalette from './WorkbenchPalette'

const baseProps = {
  selected: [],
  selectedLabel: '',
  inspectorOpen: false,
  onSelectedLabelChange: vi.fn(),
  onInspectorClose: vi.fn(),
  onCreate: vi.fn(),
  onActivateTool: vi.fn(),
  onRename: vi.fn(),
  onDelete: vi.fn(),
}

afterEach(() => {
  delete (Element.prototype as { scrollIntoView?: unknown }).scrollIntoView
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('WorkbenchPalette', () => {
  it('presents icon tools with accessible custom tooltips', () => {
    render(<WorkbenchPalette {...baseProps} />)

    const railIdentity = screen.getByRole('img', { name: 'Modeling tools' })
    const start = screen.getByRole('button', { name: 'Start event' })
    const tooltipId = start.getAttribute('aria-describedby')
    expect(start).toHaveClass('palette-item')
    expect(start).not.toHaveAttribute('title')
    expect(tooltipId).toBeTruthy()
    expect(document.getElementById(tooltipId!)).not.toBeInTheDocument()
    expect(railIdentity.querySelector('svg')).toBeInTheDocument()
    expect(railIdentity).toHaveAttribute('aria-describedby', 'modeling-tools-tip')
    expect(document.querySelector('.rail-brand')).not.toBeInTheDocument()
    expect(screen.queryByText('M')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Manual task' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'More elements' })).not.toBeInTheDocument()

    fireEvent.focus(start)
    expect(document.getElementById(tooltipId!)).toHaveAttribute('role', 'tooltip')
    expect(document.getElementById(tooltipId!)).toHaveTextContent('Choose, then place on the canvas.')
    expect(document.getElementById(tooltipId!)?.parentElement).toBe(document.body)
  })

  it('shows the single-element property popover only when explicitly opened', () => {
    const selected = [{ id: 'Task_1', type: 'bpmn:Task', label: 'Review request' }]
    const { rerender } = render(<WorkbenchPalette {...baseProps} selected={selected} selectedLabel="Review request" />)

    expect(screen.queryByRole('region', { name: 'Element properties' })).not.toBeInTheDocument()

    rerender(<WorkbenchPalette {...baseProps} selected={selected} selectedLabel="Review request" inspectorOpen />)
    expect(screen.getByRole('region', { name: 'Element properties' })).toBeInTheDocument()
    expect(screen.getByLabelText('Element name')).toHaveValue('Review request')
    fireEvent.click(screen.getByRole('button', { name: 'Rename' }))
    fireEvent.click(screen.getByRole('button', { name: 'Delete' }))
    expect(baseProps.onRename).toHaveBeenCalled()
    expect(baseProps.onDelete).toHaveBeenCalled()

    fireEvent.click(screen.getByRole('button', { name: 'Close element properties' }))
    expect(baseProps.onInspectorClose).toHaveBeenCalled()

    rerender(<WorkbenchPalette {...baseProps} selected={[]} inspectorOpen />)
    expect(screen.queryByRole('region', { name: 'Element properties' })).not.toBeInTheDocument()
  })

  it('does not show single-element properties for a multi-selection', () => {
    render(<WorkbenchPalette
      {...baseProps}
      selected={[
        { id: 'Task_1', type: 'bpmn:Task' },
        { id: 'Task_2', type: 'bpmn:Task' },
      ]}
    />)

    expect(screen.queryByRole('region', { name: 'Element properties' })).not.toBeInTheDocument()
  })
})
