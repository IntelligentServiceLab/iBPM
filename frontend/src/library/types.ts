import type { CanonicalProcessFormat, ProcessNotation } from '../workbench/types'

/** Metadata returned by the existing P1 versions endpoint; not a process-list API. */
export interface ProcessVersionMetadata {
  process_id: string
  library_id: string
  version_id: string
  parent_version_id: string | null
  title: string
  description: string
  description_source: 'manual' | 'model' | 'import_metadata'
  format: CanonicalProcessFormat
  notation: ProcessNotation
  checksum_sha256: string
  created_at: string
  is_current: boolean
  indexed: boolean
}

export interface ProcessVersionListResponse {
  process_id: string
  versions: ProcessVersionMetadata[]
}

export type ImportItemStatus = 'received' | 'processing' | 'retry_pending' | 'awaiting_description' | 'unsupported' | 'failed' | 'skipped' | 'deleted'
export type ImportJobStatus = 'receiving' | 'received' | 'processing' | 'retry_pending' | 'awaiting_description' | 'completed_with_issues' | 'rejected' | 'ready' | 'completed'

export interface ImportCapabilities {
  library_id: 'default'
  library_title: string
  mode: 'controlled_shared_token' | 'session'
  max_zip_bytes: number
  max_files: number
  max_file_bytes: number
  terminal_stage: 'awaiting_description' | 'ready'
  indexing_enabled: boolean
}

export interface ImportJob {
  import_job_id: string
  library_id: string
  source_namespace: string
  archive_name: string
  created_at: number
  updated_at: number
  status: ImportJobStatus
  total_files: number
  completed: number
  pending: number
  saved: number
  converted: number
  awaiting_description: number
  unsupported: number
  failed: number
  skipped: number
  indexed: number
  pipeline_pending?: number
  pipeline_failed?: number
  polling_required: boolean
  error_code: string | null
  error_message: string | null
}

export interface ImportItem {
  item_id: string
  relative_path: string
  file_format: string
  byte_size: number
  checksum: string | null
  status: ImportItemStatus
  process_id: string | null
  version_id: string | null
  error_code: string | null
  error_message: string | null
  warnings: string[]
  attempts: number
  max_attempts: number
  can_retry: boolean
  indexed: boolean
  processing_status?: string | null
}

export interface ImportJobsPage { jobs: ImportJob[]; total: number; page: number; page_size: number }
export interface ImportItemsPage { items: ImportItem[]; total: number; page: number; page_size: number }
export interface ImportReceipt { import_job_id: string; status: 'received'; total_files: number }

export interface LibraryProcess {
  process_id: string
  version_id: string | null
  source_kind?: 'baseline' | 'library'
  asset_id?: string
  title: string
  description?: string | null
  format: CanonicalProcessFormat
  created_at: string | null
  processing_status: string
  index_status: string
  indexed: boolean
  error_code: string | null
  can_retry: boolean
}
export interface BaselineCapabilities {
  library_id: 'baseline'
  enabled: boolean
  asset_id?: string
  counts?: LibraryProcessesPage['counts']
}
export interface LibraryProcessesPage {
  items: LibraryProcess[]
  total: number
  counts: { total: number; ready: number; pending: number }
  page: number
  page_size: number
}
