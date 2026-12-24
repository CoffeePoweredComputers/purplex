/**
 * Test fixture: programming language metadata in the shape
 * GET /api/programming-languages/ serves (LanguageService.get_language_metadata).
 */
import type { ProgrammingLanguagesResponse } from '../types'

export const LANGUAGE_METADATA: ProgrammingLanguagesResponse = {
  languages: [
    {
      key: 'python', label: 'Python', ace_mode: 'python', comment_prefix: '#',
      signature_types: ['int', 'float', 'bool', 'str', 'list[int]'],
      features: { suggested_trace: true },
    },
    {
      key: 'java', label: 'Java', ace_mode: 'java', comment_prefix: '//',
      signature_types: ['int', 'float', 'bool', 'str', 'list[int]'],
      features: { suggested_trace: false },
    },
    {
      key: 'c', label: 'C', ace_mode: 'c_cpp', comment_prefix: '//',
      signature_types: ['int', 'float', 'bool', 'str', 'list[int]'],
      features: { suggested_trace: false },
    },
  ],
  problem_types: {
    eipl: ['python', 'java', 'c'],
    debug_fix: ['python', 'java', 'c'],
    refute: ['python', 'java', 'c'],
    probeable_code: ['python', 'java', 'c'],
    probeable_spec: ['python', 'java', 'c'],
    mcq: ['python'],
  },
  default: 'python',
}
