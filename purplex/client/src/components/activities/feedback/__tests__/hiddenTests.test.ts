import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import Feedback from '@/components/Feedback.vue'
import CorrectnessModal from '@/modals/CorrectnessModal.vue'
import { feedbackFor } from '@/embed/embedResults'
import type { ActivityProblem } from '@/components/activities/types'
import type { UnifiedSubmissionResult } from '@/types'
import DebugFixFeedback from '../DebugFixFeedback.vue'
import HiddenTestsLine from '../HiddenTestsLine.vue'
import ProbeableFeedback from '../ProbeableFeedback.vue'

const CODE = 'def f(x):\n    return x'
const stubs = {
  Teleport: true,
  Editor: true,
  PyTutorModal: true,
  SegmentAnalysisModal: true,
}

const row = (isSuccessful: boolean, i: number) => ({
  isSuccessful,
  function_call: `f(${i})`,
  expected_output: i,
  actual_output: isSuccessful ? i : -1,
  error: '',
})

/** One version as the server sends it: 2 visible tests and 5 hidden ones. */
function version(rows = [row(true, 0), row(false, 1)], hidden: unknown = { passed: 3, total: 5 }) {
  return {
    success: false,
    testsPassed: 4,
    totalTests: 7,
    test_results: rows,
    results: rows,
    hidden_tests: hidden,
  }
}

const line = (wrapper: { find: (s: string) => { exists: () => boolean; text: () => string } }) =>
  wrapper.find('.hidden-tests-line')

describe('HiddenTestsLine', () => {
  it('shows the counts', () => {
    const wrapper = mount(HiddenTestsLine, { props: { hiddenTests: { passed: 3, total: 5 } } })
    expect(wrapper.text()).toBe('3 of 5 hidden tests passed')
  })

  it('uses the singular for one hidden test', () => {
    const wrapper = mount(HiddenTestsLine, { props: { hiddenTests: { passed: 0, total: 1 } } })
    expect(wrapper.text()).toBe('0 of 1 hidden test passed')
  })

  it.each([null, undefined])('shows nothing for %s', hiddenTests => {
    const wrapper = mount(HiddenTestsLine, { props: { hiddenTests } })
    expect(wrapper.text()).toBe('')
  })
})

describe('hidden tests in the results views', () => {
  it('Debug-fix: next to the visible groups, which count visible tests only', () => {
    const wrapper = mount(DebugFixFeedback, {
      props: { codeResults: [CODE], testResults: [version()] as never },
      global: { stubs },
    })
    expect(line(wrapper).text()).toBe('3 of 5 hidden tests passed')
    expect(wrapper.find('.count-item.passing').text()).toContain('1 Passing')
    expect(wrapper.find('.count-item.failing').text()).toContain('1 Failing')
  })

  it.each(['probeable_code', 'probeable_spec'])('%s: hidden tests are no pips', problemType => {
    const wrapper = mount(ProbeableFeedback, {
      props: {
        problemType,
        codeResults: [CODE],
        testResults: [{ ...version(), totalTests: 8, lockedCount: 1, visibleCount: 2 }] as never,
      },
      global: { stubs },
    })
    expect(wrapper.findAll('.pip').map(p => p.classes()[1])).toEqual(['pass', 'fail', 'lock'])
    expect(line(wrapper).text()).toBe('3 of 5 hidden tests passed')
  })

  it('Probeable: every visible test passed but a hidden one failed', () => {
    const wrapper = mount(ProbeableFeedback, {
      props: {
        codeResults: [CODE],
        testResults: [
          { ...version([row(true, 0), row(true, 1)]), lockedCount: 0, visibleCount: 2 },
        ] as never,
      },
      global: { stubs },
    })
    expect(wrapper.findAll('.pip').map(p => p.classes()[1])).toEqual(['pass', 'pass'])
    expect(wrapper.find('.ledger-row.fail').exists()).toBe(false)
    expect(line(wrapper).text()).toBe('3 of 5 hidden tests passed')
  })

  it('EiPL and Prompt: each version carries its counts to the modal', () => {
    const wrapper = mount(Feedback, {
      props: {
        progress: 0,
        notches: 6,
        codeResults: [CODE, CODE],
        testResults: [version(), version(undefined, null)],
      } as never,
      global: { stubs: { ...stubs, CorrectnessModal: true } },
    })
    const variants = (wrapper.vm as unknown as { variants: Array<{ hiddenTests: unknown }> }).variants
    expect(variants.map(v => v.hiddenTests)).toEqual([{ passed: 3, total: 5 }, null])
  })

  it('the modal shows the line per version, without an empty list', () => {
    const variant = { code: CODE, passing: false, testsPassed: 3, testsTotal: 5, tests: [] }
    const wrapper = mount(CorrectnessModal, {
      props: { isVisible: true, variants: [{ ...variant, hiddenTests: { passed: 3, total: 5 } }] },
      global: { stubs },
    })
    expect(line(wrapper).text()).toBe('3 of 5 hidden tests passed')
    expect(wrapper.find('.tests-list').exists()).toBe(false)
  })

  it.each(['eipl', 'prompt', 'debug_fix', 'probeable_code', 'probeable_spec'])(
    'the embed hands the counts to the %s feedback',
    problemType => {
      const feedback = feedbackFor(
        { problem_type: problemType } as ActivityProblem,
        { score: 0, result: { test_results: [version()] } } as unknown as UnifiedSubmissionResult,
        ''
      )
      expect(feedback?.testResults).toMatchObject([{ hidden_tests: { passed: 3, total: 5 } }])
    }
  )
})
