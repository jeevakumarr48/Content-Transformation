export type JobStatus = 'queued' | 'processing' | 'completed' | 'failed' | 'cancelled'

export interface QualityCheck {
  id: string
  label: string
  status: 'pass' | 'warn' | 'fail' | 'info'
  detail: string
}

export interface Quality {
  method: string
  disclaimer: string
  checks: QualityCheck[]
  summary: Record<'pass' | 'warn' | 'fail' | 'info', number>
}

export interface ChunkInfo {
  index: number
  uid: string
  stage: 'map' | 'reduce'
  status: 'pending' | 'processing' | 'completed' | 'failed'
  words: number
  heading: string | null
  attempts: number
  cached: boolean
  provider: string | null
  error: string | null
}

export interface TransformSettings {
  mode: string
  tone: string
  output_format: string
  length: 'short' | 'medium' | 'detailed'
  custom_length: string
  custom_instructions: string
  preserve_meaning: boolean
  preserve_facts: boolean
  preserve_terminology: boolean
  variation?: number
}

export interface Job {
  id: string
  status: JobStatus
  stage: string
  mode: string
  mode_label: string
  tone: string
  output_format: string
  length: string
  options: TransformSettings
  source_name: string | null
  parent_id: string | null
  strategy: 'direct' | 'per_chunk' | 'map_reduce' | null
  provider: string | null
  model: string | null
  fallback_used: boolean
  input_words: number
  input_chars: number
  estimated_tokens: number
  output_words: number | null
  total_chunks: number
  completed_chunks: number
  failed_chunks: number
  processed_words: number
  remaining_words: number
  usage: { input_tokens: number; output_tokens: number; ai_calls: number; cached_calls: number }
  warnings: string[]
  error: string | null
  created_at: string
  updated_at: string
  completed_at: string | null
  duration_s: number | null
  edited: boolean
  duplicate?: boolean
  original_preview?: string
  output_preview?: string | null
  original_text?: string
  generated_text?: string | null
  edited_text?: string | null
  quality?: Quality | null
  chunks?: ChunkInfo[]
}

export interface Option { key: string; label: string; description?: string; strategy?: string }
export interface Catalog { modes: Option[]; tones: Option[]; formats: Option[]; lengths: Option[] }

export interface Estimate {
  words: number
  characters: number
  estimated_tokens: number
  reading_time_minutes: number
  paragraphs: number
  size_class: { key: string; label: string }
  strategy: 'direct' | 'per_chunk' | 'map_reduce'
  chunk_count: number
  chunk_target_tokens: number
  estimated_ai_calls: number
  estimated_output_tokens: number
  estimated_cost_usd: number | null
  over_capacity: boolean
  warnings: string[]
  concurrency: number
}

export interface ProviderInfo { name: string; configured: boolean; model: string; primary: boolean; in_fallback_chain: boolean }

export interface Health {
  status: 'ok' | 'degraded'
  version: string
  database: string
  ai_ready: boolean
  provider_order: string[]
  active_jobs: number
  config: {
    environment: string
    primary_provider: string
    fallback_enabled: boolean
    providers: ProviderInfo[]
    mock_provider_active: boolean
    job_runner?: 'background' | 'request'
    limits: Record<string, number>
    pricing_configured: boolean
    warnings: string[]
  }
}

export interface Usage {
  transformations: number
  input_words: number
  output_words: number
  input_tokens: number
  output_tokens: number
  ai_calls: number
  cached_calls: number
  chunks: number
  by_status: Record<string, number>
  by_mode: Record<string, number>
  by_provider: Record<string, number>
  estimated_cost_usd: number | null
}

export interface UploadResult {
  filename: string
  extension: string
  pages: number | null
  text: string
  stats: { words: number; characters: number; estimated_tokens: number }
  warnings: string[]
}
