import { fireEvent, render, screen } from '@testing-library/react'
import { useState } from 'react'
import { describe, expect, it } from 'vitest'
import ResizableDivider from './ResizableDivider'

function Harness({ availableMax = 500, side = 'right' }: { availableMax?: number; side?: 'left' | 'right' }) {
  const [value, setValue] = useState(360)
  const [collapsed, setCollapsed] = useState(false)
  return <>
    <ResizableDivider
      side={side}
      label={side === 'left' ? 'Resize tools and canvas panels' : 'Resize canvas and assistant panels'}
      panelLabel={side === 'left' ? 'modeling tools' : 'process assistant'}
      value={value}
      defaultValue={360}
      minValue={280}
      collapsed={collapsed}
      getAvailableMax={() => availableMax}
      onChange={setValue}
      onCollapsedChange={setCollapsed}
    />
    <output>{collapsed ? 0 : value}</output>
  </>
}

describe('ResizableDivider', () => {
  it('supports keyboard resizing, available-space limits, and reset', () => {
    render(<Harness />)
    const divider = screen.getByRole('separator', { name: 'Resize canvas and assistant panels' })

    expect(divider).toHaveAttribute('aria-orientation', 'vertical')
    expect(divider).toHaveAttribute('aria-valuemin', '0')
    expect(divider).toHaveAttribute('aria-valuemax', '500')
    expect(divider).toHaveAttribute('aria-valuenow', '360')

    fireEvent.keyDown(divider, { key: 'ArrowLeft' })
    expect(screen.getByText('376')).toBeInTheDocument()
    fireEvent.keyDown(divider, { key: 'End' })
    expect(screen.getByText('500')).toBeInTheDocument()
    fireEvent.keyDown(divider, { key: 'Home' })
    expect(screen.getByText('0')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Expand process assistant' })).toHaveAttribute('aria-expanded', 'false')
    fireEvent.click(screen.getByRole('button', { name: 'Expand process assistant' }))
    expect(screen.getByText('500')).toBeInTheDocument()
    fireEvent.doubleClick(divider)
    expect(screen.getByText('360')).toBeInTheDocument()
  })

  it('resizes with pointer movement and clamps both boundaries', () => {
    render(<Harness availableMax={500} />)
    const divider = screen.getByRole('separator')

    fireEvent.pointerDown(divider, { pointerId: 1, clientX: 600 })
    fireEvent.pointerMove(divider, { pointerId: 1, clientX: 400 })
    expect(screen.getByText('500')).toBeInTheDocument()
    fireEvent.pointerUp(divider, { pointerId: 1, clientX: 400 })

    fireEvent.pointerDown(divider, { pointerId: 2, clientX: 400 })
    fireEvent.pointerMove(divider, { pointerId: 2, clientX: 650 })
    expect(screen.getByText('280')).toBeInTheDocument()
    fireEvent.pointerMove(divider, { pointerId: 2, clientX: 1000 })
    expect(screen.getByText('0')).toBeInTheDocument()
    fireEvent.pointerUp(divider, { pointerId: 2, clientX: 1000 })
  })

  it('uses natural drag and arrow-key directions for a left panel', () => {
    render(<Harness availableMax={500} side="left" />)
    const divider = screen.getByRole('separator', { name: 'Resize tools and canvas panels' })

    fireEvent.keyDown(divider, { key: 'ArrowRight' })
    expect(screen.getByText('376')).toBeInTheDocument()
    fireEvent.keyDown(divider, { key: 'ArrowLeft' })
    expect(screen.getByText('360')).toBeInTheDocument()

    fireEvent.pointerDown(divider, { pointerId: 3, clientX: 300 })
    fireEvent.pointerMove(divider, { pointerId: 3, clientX: 400 })
    expect(screen.getByText('460')).toBeInTheDocument()
    fireEvent.pointerUp(divider, { pointerId: 3, clientX: 400 })

    fireEvent.click(screen.getByRole('button', { name: 'Collapse modeling tools' }))
    expect(screen.getByText('0')).toBeInTheDocument()
    fireEvent.keyDown(divider, { key: 'Enter' })
    expect(screen.getByText('460')).toBeInTheDocument()
  })
})
