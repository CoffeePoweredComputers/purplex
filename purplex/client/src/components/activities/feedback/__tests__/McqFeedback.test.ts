/**
 * McqFeedback with and without the correct answer in the result: a problem
 * set can withhold it (reveal_mcq_answers), and then the server sends no
 * correct_option, correct_options or explanation at all.
 */
import { mount } from '@vue/test-utils';
import { createI18n } from 'vue-i18n';
import { describe, expect, it } from 'vitest';
import feedback from '@/i18n/locales/en/feedback.json';
import type { McqResult } from '../../types';
import McqFeedback from '../McqFeedback.vue';

const i18n = createI18n({ legacy: false, locale: 'en', messages: { en: feedback } });

const verdict: McqResult = {
  is_correct: false,
  score: 0,
  selected_option: { id: 'a', text: 'Option a' },
  selected_options: [{ id: 'a', text: 'Option a' }],
};
const correct = { id: 'b', text: 'Option b', explanation: 'Because b.' };

const render = (mcqResult: McqResult) =>
  mount(McqFeedback, { props: { mcqResult }, global: { plugins: [i18n] } });

const answers = (wrapper: ReturnType<typeof render>) =>
  wrapper.findAll('.answer-section').map((section) => [
    section.find('.answer-label').text(),
    section.find('.answer-value').text(),
  ]);

describe('McqFeedback', () => {
  it('shows the correct answer and its explanation when they are sent', () => {
    const wrapper = render({ ...verdict, correct_option: correct, correct_options: [correct] });
    expect(answers(wrapper)).toEqual([
      ['Your Answer', 'Option a'],
      ['Correct Answer', 'Option b'],
    ]);
    expect(wrapper.find('.explanation-text').text()).toBe('Because b.');
  });

  it('shows only the verdict on a wrong answer when they are withheld', () => {
    const wrapper = render(verdict);
    expect(wrapper.find('.result-label').text()).toBe('Not yet correct');
    expect(wrapper.find('.result-score').exists()).toBe(false);
    expect(answers(wrapper)).toEqual([['Your Answer', 'Option a']]);
    expect(wrapper.find('.explanation-section').exists()).toBe(false);
    expect(wrapper.text()).not.toContain('Unknown');
  });

  it('shows only the verdict on a right answer when they are withheld', () => {
    const wrapper = render({ ...verdict, is_correct: true, score: 100 });
    expect(wrapper.find('.result-label').text()).toBe('Correct!');
    expect(answers(wrapper)).toEqual([['Your Answer', 'Option a']]);
    expect(wrapper.find('.explanation-section').exists()).toBe(false);
  });

  it('shows partial credit of a multiple-answer problem when they are sent', () => {
    const wrapper = render({ ...verdict, score: 50, correct_options: [correct] });
    expect(wrapper.find('.result-label').text()).toBe('Partially Correct');
    expect(wrapper.find('.result-score').text()).toBe('Score: 50%');
  });
});
