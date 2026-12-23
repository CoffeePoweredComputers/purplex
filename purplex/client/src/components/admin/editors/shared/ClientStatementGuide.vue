<template>
  <!-- How to write the statement of an "Ask the Client" (probeable) problem -->
  <aside
    class="statement-guide"
    aria-labelledby="statement-guide-title"
  >
    <h3 id="statement-guide-title">
      {{ $t('admin.editors.probeable.statementGuide.title') }}
    </h3>
    <p>{{ $t('admin.editors.probeable.statementGuide.intro') }}</p>
    <ul>
      <li>{{ $t('admin.editors.probeable.statementGuide.leaveOut') }}</li>
      <li>{{ $t('admin.editors.probeable.statementGuide.signature') }}</li>
      <li>{{ $t('admin.editors.probeable.statementGuide.discoverable') }}</li>
    </ul>
  </aside>
</template>

<style scoped>
.statement-guide {
  padding: var(--spacing-lg) var(--spacing-xl);
  background: var(--color-bg-panel);
  border: 2px solid var(--color-border);
  border-radius: var(--radius-lg);
  color: var(--color-text-primary);
  font-size: var(--font-size-sm);
  line-height: 1.5;
  text-align: left;
}

.statement-guide h3 {
  margin: 0 0 var(--spacing-sm);
  font-size: var(--font-size-base);
  font-weight: 600;
}

.statement-guide p {
  margin: 0 0 var(--spacing-sm);
}

.statement-guide ul {
  margin: 0;
  padding-left: var(--spacing-xl);
}
</style>
