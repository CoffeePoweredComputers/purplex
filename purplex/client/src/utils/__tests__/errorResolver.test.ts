import { describe, expect, it } from 'vitest'
import { createI18n } from 'vue-i18n'
import en from '@/i18n/locales/en'
import es from '@/i18n/locales/es'
import hi from '@/i18n/locales/hi'
import embedEn from '@/i18n/locales/en/embed.json'
import { requestErrorText } from '@/components/activities/inputs/shared/requestError'
import { resolveApiError } from '../errorResolver'

const translator = (locale: 'en' | 'es' | 'hi') => {
  const { t } = createI18n({
    legacy: false,
    locale,
    messages: { en: { ...en, ...embedEn }, es, hi },
    missingWarn: false,
    fallbackWarn: false,
  }).global
  return (key: string, params: Record<string, unknown>): string => t(key, params)
}

describe('resolveApiError', () => {
  const wrongType = {
    error: "Parameter 'n' must be a String[]",
    code: 'wrong_type',
    error_params: { name: 'n', type: 'String[]' },
  }

  it('translates the code and fills in its values', () => {
    expect(resolveApiError(wrongType, 'x', translator('es')))
      .toBe('El parámetro n debe ser de tipo String[].')
    const hindi = resolveApiError(wrongType, 'x', translator('hi'))
    expect(hindi).toContain('String[]')
    expect(hindi).not.toContain('must be')
  })

  it('shows a value with message syntax in it as it is', () => {
    const detail = 'KeyError: {a} @:b | c'
    expect(resolveApiError(
      { error: detail, code: 'client_error', error_params: { detail } }, 'x', translator('es'),
    )).toBe(`El cliente se detuvo con un error con estas entradas: ${detail}`)
  })

  it('falls back to the server text for an unknown code, then to the key', () => {
    const t = translator('es')
    expect(resolveApiError({ error: 'Server text', code: 'no_such_code' }, 'x', t)).toBe('Server text')
    expect(resolveApiError({ error: 'Server text' }, 'x', t)).toBe('Server text')
    expect(resolveApiError(undefined, 'errors.api.not_found', t)).toBe('El recurso solicitado no fue encontrado.')
  })
})

describe('requestErrorText', () => {
  it('reads the code of a refused request', () => {
    const error = { response: { status: 404, data: { error: 'Problem not found', code: 'not_found' } } }
    expect(requestErrorText(error, 'x', translator('es'))).toBe('El recurso solicitado no fue encontrado.')
  })

  it('uses the fallback when there was no response', () => {
    expect(requestErrorText(new Error('Network Error'), 'errors.api.not_found', translator('es')))
      .toBe('El recurso solicitado no fue encontrado.')
  })

  it.each(['demo_limit_reached', 'demo_unavailable'])('has a message for %s', (code) => {
    const text = requestErrorText(
      { response: { status: 429, data: { error: 'Server text', code } } }, 'x', translator('en'),
    )
    expect(text).not.toBe('Server text')
    expect(text).not.toMatch(/^\w+(\.\w+)+$/)
  })
})
