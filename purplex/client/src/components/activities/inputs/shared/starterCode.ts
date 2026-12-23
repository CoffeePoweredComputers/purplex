/**
 * Code the Probeable Code editor starts from: in Java and C, the function with
 * its declared types and an empty body; '' for Python and while the signature
 * is hidden or cannot be rendered. The embed uses it to tell an untouched editor.
 */
import type { ActivityProblem } from '../../types'
import { starterFunction } from '../../../../utils/signatureForm'

export function starterCode(
  problem: Pick<ActivityProblem, 'problem_type' | 'programming_language' | 'probe_config'>,
  t: (key: string) => string,
): string {
  if (problem?.problem_type !== 'probeable_code') {
    return ''
  }
  return starterFunction(
    problem.probe_config?.function_signature,
    problem.programming_language,
    t('problems.probeableCode.starterComment'),
  )
}
