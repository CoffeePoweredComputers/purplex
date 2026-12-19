/**
 * The embed's trims of the shared feedback components (EmbedProblem passes
 * them through FeedbackSelector as attributes). Their defaults keep the app
 * as it was.
 */
import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import DebugFixFeedback from '../DebugFixFeedback.vue'
import EiplFeedback from '../EiplFeedback.vue'
import ProbeableFeedback from '../ProbeableFeedback.vue'
import PromptFeedback from '../PromptFeedback.vue'

const CODE = 'def f(x):\n    return x'
const row = { isSuccessful: true, function_call: 'f(1)', expected_output: 1, actual_output: 1 }
const codeEntry = { success: true, testsPassed: 1, totalTests: 1, test_results: [row], results: [row] }
const stubs = { Editor: true, PyTutorModal: true, SegmentAnalysisModal: true, CorrectnessModal: true }

describe('showSubmittedCode', () => {
  it.each([
    ['Debug-fix', DebugFixFeedback, {}],
    ['Probeable Code', ProbeableFeedback, { problemType: 'probeable_code' }],
  ] as const)('%s shows the submitted code unless told not to', (_label, component, extra) => {
    const props = { codeResults: [CODE], testResults: [codeEntry] as never, ...extra }
    const shown = mount(component, { props, global: { stubs } })
    expect(shown.find('.code-section').exists()).toBe(true)

    const hidden = mount(component, {
      props,
      attrs: { showSubmittedCode: false },
      global: { stubs },
    })
    expect(hidden.find('.code-section').exists()).toBe(false)
    expect(hidden.find('.feedback-header').exists()).toBe(true)
  })

  it('Probeable Spec always shows the code generated from the explanation', () => {
    const wrapper = mount(ProbeableFeedback, {
      props: {
        problemType: 'probeable_spec',
        userPrompt: 'Returns x.',
        codeResults: [CODE],
        testResults: [codeEntry] as never,
        showSubmittedCode: false,
      },
      global: { stubs },
    })
    expect(wrapper.find('.code-section').exists()).toBe(true)
  })
})

describe('showNextProblem', () => {
  const passing = { success: true, testsPassed: 1, totalTests: 1, results: [] }
  const failing = { success: false, testsPassed: 0, totalTests: 1, results: [] }
  const segmentation = { segment_count: 1, comprehension_level: 'relational', threshold: 2, segments: [] }

  function mountType(component: typeof EiplFeedback | typeof PromptFeedback, results: unknown[], attrs = {}) {
    return mount(component, {
      props: {
        codeResults: results.map(() => CODE) as never,
        testResults: results as never,
        userPrompt: 'Returns its argument.',
        segmentation: segmentation as never,
        segmentationEnabled: true,
      },
      attrs,
      global: { stubs },
    })
  }

  it.each([
    ['EiPL', EiplFeedback],
    ['Prompt', PromptFeedback],
  ] as const)('%s: a finished attempt offers "Next Problem" unless told not to', (_label, component) => {
    const app = mountType(component, [passing, passing])
    expect(app.find('.banner-button').text()).toBe('Next Problem')

    const embed = mountType(component, [passing, passing], { showNextProblem: false })
    expect(embed.find('.next-step-banner').exists()).toBe(true)
    expect(embed.find('.banner-button').exists()).toBe(false)
  })

  it('keeps the next-step button that does not leave the problem', () => {
    const embed = mountType(EiplFeedback, [passing, failing], { showNextProblem: false })
    expect(embed.find('.banner-button').exists()).toBe(true)
    expect(embed.find('.banner-button').text()).not.toBe('Next Problem')
  })
})
