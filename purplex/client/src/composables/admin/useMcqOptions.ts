/**
 * useMcqOptions - a multiple choice question: its text, its options and how
 * students choose from them.
 *
 * The options are kept as the server sent them, with their ids: a student's
 * answer is stored as the ids of the chosen options.
 */

import { computed, type ComputedRef, type Ref, ref } from 'vue';

// ===== TYPES =====

export interface McqOption {
  id: string;
  text: string;
  is_correct?: boolean;
  explanation?: string;
}

/** What is stored. */
export interface McqQuestion {
  question_text: string;
  options: McqOption[];
  allow_multiple: boolean;
  shuffle_options: boolean;
}

export type McqQuestionApi = Pick<McqQuestion, 'question_text' | 'shuffle_options'> & Partial<McqQuestion>;

export interface UseMcqOptionsReturn {
  questionText: Ref<string>;
  options: Ref<McqOption[]>;
  /** Whether a student may choose several options */
  allowMultiple: Ref<boolean>;
  shuffleOptions: Ref<boolean>;
  correctOptions: ComputedRef<McqOption[]>;
  /**
   * Whether options are marked correct one by one. Also while several are
   * marked and only one may be: the author chooses which one stays.
   */
  marksSeveral: ComputedRef<boolean>;
  canAddMore: ComputedRef<boolean>;
  canRemove: ComputedRef<boolean>;
  /** Whether the options, or how many may be chosen, are not the stored ones */
  areOptionsEdited: ComputedRef<boolean>;

  addOption: () => void;
  removeOption: (index: number) => void;
  /** Mark an option, instead of the marked one unless several can be */
  markCorrect: (index: number) => void;

  load: (question: Partial<McqQuestion> | null | undefined) => void;
  /** Get fields for API; the options only once they changed */
  getFieldsForApi: () => McqQuestionApi;
  /** What was sent is now what is stored */
  markSaved: () => void;
  reset: () => void;
}

// ===== CONSTANTS =====

export const MIN_OPTIONS = 2;
export const MAX_OPTIONS = 6;

const emptyOption = (id: string): McqOption => ({ id, text: '', is_correct: false, explanation: '' });

const emptyOptions = (): McqOption[] => [emptyOption('1'), emptyOption('2')];

// ===== COMPOSABLE =====

export const useMcqOptions = (): UseMcqOptionsReturn => {
  const questionText = ref('');
  const options = ref<McqOption[]>(emptyOptions());
  const allowMultiple = ref(false);
  const shuffleOptions = ref(false);
  /** The options as last loaded or saved; null for a new problem */
  const stored = ref<string | null>(null);

  const optionsKey = (): string => JSON.stringify([options.value, allowMultiple.value]);

  const correctOptions = computed(() => options.value.filter(option => option.is_correct));
  const marksSeveral = computed(() => allowMultiple.value || correctOptions.value.length > 1);
  const canAddMore = computed(() => options.value.length < MAX_OPTIONS);
  const canRemove = computed(() => options.value.length > MIN_OPTIONS);
  const areOptionsEdited = computed(() => stored.value !== optionsKey());

  /** Never the id of an option that was removed: answers were stored under it. */
  const newId = (): string => {
    let id = Date.now();
    while (options.value.some(option => String(option.id) === String(id))) {id++;}
    return String(id);
  };

  const markSaved = (): void => {
    stored.value = optionsKey();
  };

  const reset = (): void => {
    questionText.value = '';
    options.value = emptyOptions();
    allowMultiple.value = false;
    shuffleOptions.value = false;
    stored.value = null;
  };

  return {
    questionText,
    options,
    allowMultiple,
    shuffleOptions,
    correctOptions,
    marksSeveral,
    canAddMore,
    canRemove,
    areOptionsEdited,
    addOption: () => {
      if (canAddMore.value) {
        options.value.push(emptyOption(newId()));
      }
    },
    removeOption: (index) => {
      if (canRemove.value) {
        options.value.splice(index, 1);
      }
    },
    markCorrect: (index) => {
      if (marksSeveral.value) {
        options.value[index].is_correct = !options.value[index].is_correct;
      } else {
        options.value.forEach((option, i) => {
          option.is_correct = i === index;
        });
      }
    },
    load: (question) => {
      reset();
      questionText.value = question?.question_text ?? '';
      if (question?.options?.length) {
        options.value = question.options.map(option => ({ ...option }));
      }
      allowMultiple.value = question?.allow_multiple ?? false;
      shuffleOptions.value = question?.shuffle_options ?? false;
      markSaved();
    },
    getFieldsForApi: () => ({
      question_text: questionText.value,
      shuffle_options: shuffleOptions.value,
      ...(areOptionsEdited.value
        ? { options: options.value, allow_multiple: allowMultiple.value }
        : {}),
    }),
    markSaved,
    reset,
  };
};
