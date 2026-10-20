import { describe, expect, it } from 'vitest'
import { render } from '@testing-library/vue'
import MarkdownText from '../../src/components/MarkdownText.vue'
import { VisibleTimer } from '../../src/sessions/timer'
import { makeOptions, validMCQ } from '../../src/domain/mcq'
import { normalizeEndpoint, ApiClient, ApiError } from '../../src/api/client'
import { pageSchema } from '../../src/api/dto'
import { readableError } from '../../src/app/runtime'
import examples from '../../../core-module/docs/test-results/mobile-api-examples.json'

const page = pageSchema.parse(examples.bootstrap_pages[2])
const question = page.records[0].entity === 'question' ? page.records[0].data! : null!
describe('MCQ snapshots', () => {
  it('selects exactly the required distinct distractors and stable IDs', () => {
    const q = structuredClone(question); q.payload.distractors.push('Lista', 'Mapa')
    const first = makeOptions(q,3,() => .5), again = makeOptions(q,3,() => .5)
    expect(first).toEqual(again); expect(first.options).toHaveLength(4)
    expect(new Set(first.options.map(o => o.text)).size).toBe(4)
    expect(first.options.find(o => o.id === first.correctOptionId)?.text).toBe(q.payload.answer)
  })
  it.each(['COLA', ' ¡Cola! ', '\u200bCola', 'Ｃｏｌａ'])('rejects disguised correct distractor %s', value => {
    const q = structuredClone(question); q.payload.distractors[0] = value
    expect(validMCQ(q,3)).toBe(false); expect(() => makeOptions(q,3)).toThrow('MCQ inválida')
  })
  it('supports long statements without truncating snapshots', () => { const q = structuredClone(question); q.payload.statement = 'contenido '.repeat(20000); expect(makeOptions(q,3).options).toHaveLength(4); expect(q.payload.statement.length).toBe(200000) })
})
describe('visible time', () => {
  it('excludes hidden hours, feedback and negative monotonic deltas', () => {
    let clock = 0; const timer = new VisibleTimer(40,() => clock)
    timer.resume(); clock = 1000; expect(timer.pause()).toBe(1040)
    clock = 36000000; expect(timer.value()).toBe(1040)
    timer.resume(); clock += 100; expect(timer.pause()).toBe(1140)
    timer.resume(); clock -= 1000; expect(timer.value()).toBe(1140)
  })
  it('caps contract elapsed_ms at one day', () => { const timer = new VisibleTimer(999999999); expect(timer.value()).toBe(86400000) })
})
describe('safe Markdown', () => {
  it('renders Markdown and math, blocks HTML, scripts, JavaScript links and remote images', () => {
    const { container } = render(MarkdownText,{ props:{ text: '# Texto\n\n<script>alert(1)</script>\n\n<img src=x onerror=alert(1)>\n\n[run](javascript:alert(1))\n\n![private](https://tracking.invalid/secret)\n\n$E=mc^2$\n\n|a|b|\n|-|-|\n|1|2|\n\n```js\nconst a = 1\n```' } })
    expect(container.querySelector('script, img, iframe')).toBeNull()
    expect(container.querySelector('a[href^="javascript:"]')).toBeNull()
    expect(container.querySelector('h1')?.textContent).toBe('Texto')
    expect(container.querySelector('.katex')).not.toBeNull()
    expect(container.querySelector('table')).not.toBeNull()
    expect(container.querySelector('code')?.textContent).toContain('const a = 1')
  })
  it('marks external links and forbids KaTeX trusted HTML extensions', () => {
    const { container } = render(MarkdownText,{ props:{text:'[Example](https://example.com)\n\n$\\href{javascript:alert(1)}{x}$\n\n$\\htmlClass{evil}{x}$'} })
    expect(container.querySelector('a')?.getAttribute('rel')).toBe('noopener noreferrer')
    expect(container.querySelector('a[href^="javascript:"]')).toBeNull()
    expect(container.querySelector('.evil')).toBeNull()
  })
})
describe('HTTP security', () => {
  it('explains wrapped IndexedDB quota errors in Spanish without claiming the answer was saved', () => {
    const wrapped = new Error('Storage quota exceeded'); wrapped.name = 'QuotaExceededError'
    expect(readableError(wrapped)).toContain('No hay espacio local')
    expect(readableError(wrapped)).toContain('no se ha guardado')
  })
  it('normalizes API path and rejects insecure remote origins or URL credentials', () => {
    expect(normalizeEndpoint('/api/','https://study.example')).toBe('https://study.example/api')
    expect(() => normalizeEndpoint('http://192.168.1.2')).toThrow('HTTPS')
    expect(() => normalizeEndpoint('https://secret@example.com')).toThrow('credenciales')
    expect(() => normalizeEndpoint('https://example.com/api?token=secret')).toThrow('parámetros')
  })
  it('never includes token in errors and never follows redirects', async () => {
    let options: RequestInit | undefined
    const api = new ApiClient({endpoint:'https://example.com/api',token:'TOP-SECRET',serverId:'a'}, async (_url, init) => { options = init; return new Response(JSON.stringify({detail:'TOP-SECRET'}),{status:401}) })
    const error = await api.request('/stats/overview').catch(e => e)
    expect(error).toBeInstanceOf(ApiError); expect(JSON.stringify(error)).not.toContain('TOP-SECRET')
    expect(options?.redirect).toBe('error'); expect(options?.cache).toBe('no-store'); expect(options?.credentials).toBe('omit')
  })
  it('validates versions, IDs and state instead of applying incompatible pages', () => {
    expect(pageSchema.safeParse({...examples.bootstrap_pages[0],protocol_version:2}).success).toBe(false)
    expect(pageSchema.safeParse({...examples.bootstrap_pages[0],parameters:{...examples.bootstrap_pages[0].parameters,selection_version:'future'}}).success).toBe(false)
    const corrupt = structuredClone(examples.bootstrap_pages[0]); corrupt.records[0].id = '7'
    expect(pageSchema.safeParse(corrupt).success).toBe(false)
  })
})
