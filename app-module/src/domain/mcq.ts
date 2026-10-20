import type { Question } from '../api/dto'
import type { Option } from './models'
export function normalizeOption(text: string): string {
  return text.normalize('NFKC').toLocaleLowerCase('und').replace(/ß/g, 'ss').replace(/ς/g, 'σ').replace(/\p{Cf}/gu, '').replace(/\s+/gu, ' ').trim().replace(/^[ .!?¿¡]+|[ .!?¿¡]+$/gu, '')
}
export function validMCQ(question: Question, shown: number): boolean {
  const p = question.payload
  const keys = p.distractors.map(normalizeOption)
  return shown >= 1 && !!normalizeOption(p.statement) && !!normalizeOption(p.answer) && keys.length >= shown && keys.every(Boolean) && new Set(keys).size === keys.length && !keys.includes(normalizeOption(p.answer))
}
export function shuffled<T>(input: readonly T[], random = Math.random): T[] {
  const values = [...input]
  for (let i = values.length - 1; i > 0; i--) {
    const j = Math.floor(Math.min(0.9999999999999999, Math.max(0, random())) * (i + 1))
    ;[values[i], values[j]] = [values[j], values[i]]
  }
  return values
}
export function makeOptions(question: Question, shown: number, random = Math.random): { options: Option[]; correctOptionId: string } {
  if (!validMCQ(question, shown)) throw new Error('Pregunta MCQ inválida: opciones insuficientes o repetidas.')
  const options = shuffled([{ id: 'correct', text: question.payload.answer }, ...shuffled(question.payload.distractors, random).slice(0, shown).map((text, i) => ({ id: `distractor-${i}`, text }))], random)
  return { options, correctOptionId: 'correct' }
}
