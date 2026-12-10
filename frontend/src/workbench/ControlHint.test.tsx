import { fireEvent, render, screen } from '@testing-library/react'
import { expect, it } from 'vitest'
import ControlHint from './ControlHint'

it('connects the control to its explanation without changing its name', () => {
  render(<ControlHint text="Browse and manage your processes."><button>Process Library</button></ControlHint>)
  const control = screen.getByRole('button', { name: 'Process Library' })
  expect(control).toHaveAccessibleDescription('Browse and manage your processes.')
  expect(control).not.toHaveAttribute('href')
})

it('dismisses the explanation with Escape and restores it on a new focus', () => {
  render(<ControlHint text="Open a file on the canvas."><button>Import</button></ControlHint>)
  const button = screen.getByRole('button', { name: 'Import' })
  fireEvent.focus(button)
  fireEvent.keyDown(button, { key: 'Escape' })
  expect(button.parentElement).toHaveAttribute('data-dismissed', 'true')
  fireEvent.focus(button)
  expect(button.parentElement).toHaveAttribute('data-dismissed', 'false')
})
