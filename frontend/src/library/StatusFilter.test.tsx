import { fireEvent, render, screen } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import StatusFilter from './StatusFilter'

it('opens themed status choices and selects an actual filter value', () => {
  const change = vi.fn()
  const { rerender } = render(<StatusFilter value="" onChange={change} />)
  fireEvent.click(screen.getByRole('combobox'))
  expect(screen.getByRole('option', { name: 'All statuses' })).toHaveAttribute('aria-selected', 'true')
  expect(screen.queryByRole('option', { name: 'Not queued' })).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('option', { name: 'Pending' }))
  expect(change).toHaveBeenCalledWith('pending')
  expect(screen.queryByRole('listbox')).not.toBeInTheDocument()
  rerender(<StatusFilter value="pending" onChange={change} />)
  expect(screen.getByRole('combobox')).toHaveTextContent('Pending')
})

it('supports keyboard selection, Escape and dismissal outside the control', () => {
  const change = vi.fn()
  render(<StatusFilter value="" onChange={change} />)
  const trigger = screen.getByRole('combobox')
  fireEvent.keyDown(trigger, { key: 'ArrowDown' })
  fireEvent.keyDown(trigger, { key: 'End' })
  fireEvent.keyDown(trigger, { key: 'Enter' })
  expect(change).toHaveBeenCalledWith('issues')
  fireEvent.click(trigger)
  fireEvent.keyDown(trigger, { key: 'Escape' })
  expect(trigger).toHaveAttribute('aria-expanded', 'false')
  fireEvent.click(trigger)
  fireEvent.pointerDown(document.body)
  expect(trigger).toHaveAttribute('aria-expanded', 'false')
})
