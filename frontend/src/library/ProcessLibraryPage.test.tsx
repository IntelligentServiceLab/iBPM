import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import ProcessLibraryPage from './ProcessLibraryPage'
import { libraryClient } from './client'
import type { ImportJob } from './types'

afterEach(() => vi.restoreAllMocks())

it('separates private statistics from public examples and removes token forms', async () => {
  vi.spyOn(libraryClient, 'hasToken').mockReturnValue(false)
  vi.spyOn(libraryClient, 'baselineCapabilities').mockResolvedValue({ library_id: 'baseline', enabled: true,
    counts: { total: 7700, ready: 7700, pending: 0 } })
  vi.spyOn(libraryClient, 'listBaselineProcesses').mockResolvedValue({ items: [], total: 7700, page: 1, page_size: 20,
    counts: { total: 7700, ready: 7700, pending: 0 } })
  vi.spyOn(libraryClient, 'listProcesses').mockResolvedValue({ items: [], total: 0, page: 1, page_size: 20,
    counts: { total: 0, ready: 0, pending: 0 } })
  vi.spyOn(libraryClient, 'capabilities').mockRejectedValue(new Error('Session expired'))
  render(<ProcessLibraryPage />)
  expect(await screen.findByText('No processes yet.')).toBeVisible()
  expect(screen.getByRole('tab', { name: 'My processes' })).toHaveAttribute('aria-selected','true')
  fireEvent.click(screen.getByRole('tab', { name: 'Public examples' }))
  expect(await screen.findByText('7,700 processes')).toBeVisible()
  expect(screen.getByRole('searchbox')).toBeEnabled()
  expect(screen.queryByRole('button', { name: 'Import ZIP' })).not.toBeInTheDocument()
  expect(screen.queryByLabelText('Development access token')).not.toBeInTheDocument()
  expect(within(screen.getByRole('tablist', { name:'Library sections' })).getAllByRole('tab').map(tab => tab.textContent)).toEqual(['Processes','Import tasks'])
  expect(within(screen.getByRole('tablist', { name:'Process categories' })).getAllByRole('tab').map(tab => tab.textContent)).toEqual(['My processes','Public examples'])
  fireEvent.click(screen.getByRole('tab', { name:'Import tasks' }))
  expect(screen.queryByRole('tablist', { name:'Process categories' })).not.toBeInTheDocument()
  expect(screen.queryByRole('searchbox')).not.toBeInTheDocument()
  expect(screen.queryByLabelText('Process statistics')).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('tab', { name:'Processes' }))
  expect(screen.getByRole('tab', { name:'Public examples' })).toHaveAttribute('aria-selected','true')
  expect(await screen.findByText('7,700 processes')).toBeVisible()
})

it('keeps upload progress and acknowledged notices when switching sections', async () => {
  const counts = { total:0, ready:0, pending:0 }
  vi.spyOn(libraryClient,'baselineCapabilities').mockResolvedValue({library_id:'baseline',enabled:true})
  vi.spyOn(libraryClient,'listProcesses').mockResolvedValue({items:[],total:0,page:1,page_size:20,counts})
  vi.spyOn(libraryClient,'capabilities').mockResolvedValue({library_id:'default',library_title:'My processes',mode:'session',max_zip_bytes:1000000,max_files:2000,max_file_bytes:2000000,terminal_stage:'awaiting_description',indexing_enabled:false})
  const job: ImportJob = { import_job_id:'done', library_id:'default', source_namespace:'test', archive_name:'done.zip',created_at:1,updated_at:1,status:'awaiting_description',total_files:1,completed:1,pending:0,saved:1,converted:1,awaiting_description:1,unsupported:0,failed:0,skipped:0,indexed:0,polling_required:false,error_code:null,error_message:null }
  vi.spyOn(libraryClient,'listJobs').mockResolvedValue({jobs:[job],total:1,page:1,page_size:20})
  vi.spyOn(libraryClient,'getJob').mockResolvedValue(job)
  vi.spyOn(libraryClient,'getItems').mockResolvedValue({items:[],total:0,page:1,page_size:20})
  let finish!: (value:{import_job_id:string;status:'received';total_files:number}) => void
  vi.spyOn(libraryClient,'upload').mockImplementation((_file,_group,progress) => { progress(25,100); return new Promise(resolve => { finish = resolve }) })
  render(<ProcessLibraryPage />)
  fireEvent.click(screen.getByRole('tab',{name:'Import tasks'}))
  await waitFor(() => expect(screen.getByRole('button',{name:'Upload ZIP'})).toBeEnabled())
  const input = screen.getByLabelText('Choose process ZIP') as HTMLInputElement
  const picker = vi.spyOn(input,'click')
  fireEvent.click(screen.getByRole('button',{name:'Upload ZIP'}))
  expect(picker).toHaveBeenCalledOnce()
  expect(screen.getByRole('tab',{name:'Import tasks'})).toHaveAttribute('aria-selected','true')
  fireEvent.click(await screen.findByRole('checkbox',{name:'Acknowledge conversion of done.zip'}))
  fireEvent.change(input,{target:{files:[new File(['zip'],'new.zip',{type:'application/zip'})]}})
  fireEvent.click(screen.getByRole('button',{name:'Upload ZIP'}))
  const progress = await screen.findByRole('progressbar',{name:'Browser ZIP upload'})
  expect(progress).toHaveAttribute('value','25')
  fireEvent.click(screen.getByRole('tab',{name:'Processes'}))
  expect(progress).not.toBeVisible()
  fireEvent.click(screen.getByRole('tab',{name:'Import tasks'}))
  expect(screen.getByRole('progressbar',{name:'Browser ZIP upload'})).toBe(progress)
  expect(progress).toBeVisible()
  expect(screen.queryByRole('checkbox',{name:'Acknowledge conversion of done.zip'})).not.toBeInTheDocument()
  expect(libraryClient.capabilities).toHaveBeenCalledTimes(1)
  await act(async () => finish({import_job_id:'new',status:'received',total_files:1}))
})

it('resets pagination for search and status changes and counts matching results', async () => {
  const item = {process_id:'p',version_id:'v',title:'Approval',format:'dot' as const,created_at:null,processing_status:'ready',index_status:'ready',indexed:true,error_code:null,can_retry:false}
  vi.spyOn(libraryClient,'baselineCapabilities').mockResolvedValue({library_id:'baseline',enabled:true})
  vi.spyOn(libraryClient,'capabilities').mockRejectedValue(new Error('Unavailable'))
  const list = vi.spyOn(libraryClient,'listProcesses').mockImplementation(async(query,status,page) => ({items:[item],total:status?2:query?8:45,page:page ?? 1,page_size:20,counts:{total:45,ready:45,pending:0}}))
  render(<ProcessLibraryPage />)
  expect(await screen.findByText('45 processes')).toBeVisible()
  expect(screen.queryByText('Pending / issues')).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button',{name:'Next'}))
  await waitFor(() => expect(list).toHaveBeenLastCalledWith('','',2))
  fireEvent.change(screen.getByRole('searchbox'),{target:{value:'approval'}})
  expect(screen.queryByText('45 processes')).not.toBeInTheDocument()
  expect(await screen.findByText('8 processes')).toBeVisible()
  expect(list).toHaveBeenLastCalledWith('approval','',1)
  fireEvent.click(screen.getByRole('combobox'))
  fireEvent.click(screen.getByRole('option',{name:'Issues'}))
  expect(await screen.findByText('2 processes')).toBeVisible()
  expect(list).toHaveBeenLastCalledWith('approval','issues',1)
  fireEvent.click(screen.getByRole('button',{name:'Refresh'}))
  expect(screen.getByText('Loading processes…')).toBeVisible()
  expect(await screen.findByText('2 processes')).toBeVisible()
})
