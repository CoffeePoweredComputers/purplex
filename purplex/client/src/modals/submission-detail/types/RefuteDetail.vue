<template>
  <div class="refute-detail">
    <!-- Claim -->
    <div class="detail-section">
      <h4 class="section-label">
        {{ $t('admin.submissions.detail.claimToDisprove') }}
      </h4>
      <div class="claim-box">
        {{ typeData.claim_text }}
      </div>
    </div>

    <!-- Function context -->
    <div
      v-if="typeData.function_signature"
      class="detail-section"
    >
      <h4 class="section-label">
        {{ $t('admin.submissions.detail.functionSignature') }}
      </h4>
      <code class="signature-box">{{ signatureForDisplay(typeData.function_signature, submission.programming_language) }}</code>
    </div>

    <!-- Student's input (counterexample) -->
    <div class="detail-section">
      <h4 class="section-label">
        {{ $t('admin.submissions.detail.studentsCounterexampleInput') }}
      </h4>
      <div class="input-box">
        <code>{{ counterexample }}</code>
      </div>
    </div>

    <!-- Result -->
    <div class="detail-section">
      <div
        class="result-banner"
        :class="submission.is_correct ? 'correct' : 'incorrect'"
      >
        {{ submission.is_correct ? $t('admin.submissions.detail.validCounterexample') : $t('admin.submissions.detail.counterexampleNotValid') }}
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue';
import { loadProgrammingLanguages } from '../../../composables/useProgrammingLanguages';
import { callForDisplay, signatureForDisplay } from '../../../utils/signatureForm';
import { isPythonLanguage } from '../../../utils/valueFormat';
import type { RefuteTypeData } from '@/types';

const props = defineProps<{
  typeData: RefuteTypeData;
  submission: { raw_input?: string; is_correct?: boolean; programming_language?: string | null };
}>();

// The signature is rendered from the language metadata
void loadProgrammingLanguages();

/** The submitted arguments: the JSON as sent for Python, a call in Java and C. */
const counterexample = computed(() => {
  const raw = props.submission.raw_input ?? '';
  const language = props.submission.programming_language;
  if (isPythonLanguage(language)) {return raw;}
  try {
    const input: unknown = JSON.parse(raw);
    return input && typeof input === 'object' && !Array.isArray(input)
      ? callForDisplay(input as Record<string, unknown>, props.typeData.function_signature, language)
      : raw;
  } catch {
    return raw;
  }
});
</script>

<style scoped>
.refute-detail {
  display: flex;
  flex-direction: column;
  gap: 20px;
}

.detail-section {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.section-label {
  font-size: 14px;
  font-weight: 600;
  color: var(--color-text-primary);
  margin: 0;
}

.claim-box {
  background: var(--color-warning-bg);
  border: 1px solid var(--color-warning);
  border-radius: 4px;
  padding: 12px;
  font-size: 14px;
  line-height: 1.6;
  color: var(--color-text-primary);
  font-style: italic;
}

.signature-box {
  display: block;
  background: var(--color-bg-section);
  border: 1px solid var(--color-bg-input);
  border-radius: 4px;
  padding: 8px 12px;
  font-family: Monaco, Menlo, 'Ubuntu Mono', monospace;
  font-size: 13px;
  color: var(--color-text-primary);
}

.input-box {
  background: var(--color-bg-section);
  border: 1px solid var(--color-bg-input);
  border-radius: 4px;
  padding: 12px;
}

.input-box code {
  font-family: Monaco, Menlo, 'Ubuntu Mono', monospace;
  font-size: 13px;
  color: var(--color-text-primary);
  word-break: break-all;
}

.result-banner {
  padding: 12px 16px;
  border-radius: 4px;
  font-weight: 600;
  font-size: 14px;
  text-align: center;
}

.result-banner.correct {
  background: var(--color-success-bg);
  color: var(--color-success);
  border: 1px solid var(--color-success);
}

.result-banner.incorrect {
  background: var(--color-error-bg);
  color: var(--color-error);
  border: 1px solid var(--color-error);
}
</style>
