import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import App from '../App'
import { countWords, estimateTokens } from '../lib/text'
import { baseRoutes, job, mockApi } from './fixtures'

function renderAt(path: string) {
  window.history.pushState({}, '', path)
  return render(<App />)
}

describe('text utilities', () => {
  it('counts words and never assumes one token per word', () => {
    expect(countWords('  one two\nthree  ')).toBe(3)
    expect(estimateTokens('one two three')).toBeGreaterThan(3)
    expect(estimateTokens('')).toBe(0)
  })
})

describe('Dashboard', () => {
  it('renders real usage numbers, recent items and tools', async () => {
    mockApi({ ...baseRoutes, 'GET /history': { items: [job()], total: 1 } })
    renderAt('/dashboard')
    expect(await screen.findByText('12,345')).toBeInTheDocument()
    expect(screen.getByText('notes.txt')).toBeInTheDocument()
    expect(await screen.findByRole('button', { name: /Summarization/ })).toBeInTheDocument()
    expect(screen.getByText(/AI ready · openai/)).toBeInTheDocument()
  })

  it('shows an error banner when the backend is unreachable', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => { throw new TypeError('network') }))
    renderAt('/dashboard')
    expect((await screen.findAllByText(/Cannot reach the server/)).length).toBeGreaterThan(0)
  })
})

describe('Workspace', () => {
  it('updates counts, validates input and starts a transformation', async () => {
    const user = userEvent.setup()
    const { calls } = mockApi({
      ...baseRoutes,
      'POST /estimate': { words: 3, characters: 15, estimated_tokens: 5, reading_time_minutes: 0, paragraphs: 1,
        size_class: { key: 'standard', label: 'Standard processing' }, strategy: 'direct', chunk_count: 1, chunk_target_tokens: 2000,
        estimated_ai_calls: 1, estimated_output_tokens: 6, estimated_cost_usd: null, over_capacity: false, warnings: [], concurrency: 3 },
      'POST /transform': job({ id: 'new-job', status: 'queued' }),
      'GET /jobs/new-job': job({ id: 'new-job' }),
      'GET /history': { items: [], total: 0 },
    })
    renderAt('/workspace')
    const generate = await screen.findByRole('button', { name: /Transform/ })
    expect(generate).toBeDisabled()
    await user.type(screen.getByLabelText('Content to transform'), 'Hello there world')
    expect(screen.getAllByText('3').length).toBeGreaterThan(0)
    await waitFor(() => expect(generate).toBeEnabled())
    await user.selectOptions(screen.getByLabelText('Tone'), 'formal')
    await user.click(generate)
    await waitFor(() => expect(window.location.pathname).toBe('/results/new-job'))
    const body = calls.find((c) => c.method === 'POST' && c.path === '/transform')!.body as Record<string, unknown>
    expect(body).toMatchObject({ text: 'Hello there world', tone: 'formal', mode: 'paraphrase' })
  })

  it('requires instructions for custom mode', async () => {
    const user = userEvent.setup()
    mockApi({ ...baseRoutes, 'POST /estimate': () => new Response('{}', { status: 500 }) })
    renderAt('/workspace')
    await user.type(await screen.findByLabelText('Content to transform'), 'Some text')
    await user.click(screen.getByRole('radio', { name: /Custom/ }))
    expect(screen.getByRole('button', { name: /Transform/ })).toBeDisabled()
    expect(screen.getByText('Custom transformation needs instructions.')).toBeInTheDocument()
  })

  it('uploads a document and shows extracted text for editing', async () => {
    const user = userEvent.setup()
    mockApi({ ...baseRoutes, 'POST /estimate': () => new Response('{}', { status: 500 }),
      'POST /upload': { filename: 'doc.docx', extension: 'docx', pages: null, text: 'Extracted words here',
                        stats: { words: 3, characters: 20, estimated_tokens: 6 }, warnings: [] } })
    renderAt('/workspace')
    const input = await screen.findByLabelText('Upload document')
    await user.upload(input, new File(['x'], 'doc.docx', { type: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document' }))
    await waitFor(() => expect(screen.getByLabelText('Content to transform')).toHaveValue('Extracted words here'))
    expect(screen.getByText('doc.docx')).toBeInTheDocument()
  })
})

describe('Results', () => {
  it('shows original and generated content and copies output', async () => {
    const user = userEvent.setup()
    const writeText = vi.fn(async () => {})
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
    mockApi({ ...baseRoutes, 'GET /jobs/job-1': job(), 'GET /history': { items: [job()], total: 1 } })
    renderAt('/results/job-1')
    expect(await screen.findByText('A cat took a seat.')).toBeInTheDocument()
    expect(screen.getByText('The cat sat down.')).toBeInTheDocument()
    expect(screen.getByText('Completeness')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /Copy/ }))
    expect(writeText).toHaveBeenCalledWith('A cat took a seat.')
  })

  it('shows live chunk progress and retry for failed jobs', async () => {
    mockApi({ ...baseRoutes, 'GET /history': { items: [], total: 0 },
      'GET /jobs/job-2': job({ id: 'job-2', status: 'failed', stage: 'failed', strategy: 'per_chunk', total_chunks: 4, completed_chunks: 3,
        failed_chunks: 1, processed_words: 3000, remaining_words: 1000, input_words: 4000, error: '1 of 4 chunks failed',
        generated_text: null, chunks: [0, 1, 2, 3].map((i) => ({ index: i, uid: `c${i}`, stage: 'map', status: i === 3 ? 'failed' : 'completed',
          words: 1000, heading: null, attempts: 1, cached: false, provider: 'openai', error: null })) }) })
    renderAt('/results/job-2')
    expect(await screen.findByText('3 of 4 chunks')).toBeInTheDocument()
    expect(screen.getByText('1 of 4 chunks failed')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Retry failed chunks/ })).toBeInTheDocument()
  })
})

describe('History', () => {
  it('lists items and deletes after confirmation', async () => {
    const user = userEvent.setup()
    const { calls } = mockApi({ ...baseRoutes, 'GET /history': { items: [job()], total: 1 }, 'DELETE /history/job-1': { deleted: 'job-1' } })
    renderAt('/history')
    expect(await screen.findByText('notes.txt')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Delete' }))
    const dialog = screen.getByRole('dialog')
    await user.click(within(dialog).getByRole('button', { name: /Delete/ }))
    await waitFor(() => expect(calls.some((c) => c.method === 'DELETE' && c.path === '/history/job-1')).toBe(true))
    await waitFor(() => expect(screen.queryByText('notes.txt')).not.toBeInTheDocument())
  })
})

describe('Settings', () => {
  it('shows provider status without any secrets and switches theme', async () => {
    const user = userEvent.setup()
    mockApi(baseRoutes)
    renderAt('/settings')
    expect(await screen.findByText('gpt-x')).toBeInTheDocument()
    expect(screen.getAllByText('Configured')).toHaveLength(2)
    await user.click(screen.getByRole('radio', { name: 'Dark' }))
    expect(document.documentElement.classList.contains('dark')).toBe(true)
  })
})
