import type { LibraryProcess } from './types'

export const processStatusOptions = [
  { value: '', label: 'All statuses' }, { value: 'ready', label: 'Ready' },
  { value: 'pending', label: 'Pending' }, { value: 'issues', label: 'Issues' },
]

export function processStatus(item: LibraryProcess) {
  const value = item.indexed ? 'ready'
    : ['failed', 'unsupported'].includes(item.processing_status) ? 'issues' : 'pending'
  return {
    value,
    label: processStatusOptions.find(option => option.value === value)!.label,
  }
}
