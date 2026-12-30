import { describe, expect, it } from 'vitest';
import { withSetup } from '@/test/setup';
import { parseTypeAnnotation } from '@/utils/typeSystem';
import { useTestCases } from '../useTestCases';
import type { FunctionParameter } from '../useFunctionSignature';
import type { TestCaseDisplay } from '@/types';

/**
 * Integration tests for convertForBackend type-aware conversion (#136).
 *
 * The instructor authoring panel and the persisted DB value must carry the
 * author's declared type. A str-typed function whose test case reads "123" must
 * be sent as the string "123", not coerced to int 123 — otherwise students fail
 * a correct string answer.
 */

function param(type: string): FunctionParameter {
  return {
    name: 'p',
    type,
    simplifiedType: type.toLowerCase().split('[')[0],
    typeSpec: parseTypeAnnotation(type),
  };
}

function makeCase(inputs: unknown[], expected_output: unknown): TestCaseDisplay {
  return {
    inputs,
    expected_output,
    description: '',
    is_hidden: false,
    is_sample: true,
    order: 0,
    error: null,
  } as TestCaseDisplay;
}

describe('useTestCases.convertForBackend (type-aware)', () => {
  it('keeps a numeric-looking expected_output as a string for a -> str function', () => {
    const tc = withSetup(() => useTestCases());
    tc.testCases.value = [makeCase(['456'], '123')];

    const [out] = tc.convertForBackend([param('str')], 'str');

    expect(out.expected_output).toBe('123');
    expect(typeof out.expected_output).toBe('string');
    // str-typed input argument is likewise preserved
    expect(out.inputs[0]).toBe('456');
    expect(typeof out.inputs[0]).toBe('string');
  });

  it('still coerces to int for an int-returning function', () => {
    const tc = withSetup(() => useTestCases());
    tc.testCases.value = [makeCase(['456'], '123')];

    const [out] = tc.convertForBackend([param('int')], 'int');

    expect(out.expected_output).toBe(123);
    expect(typeof out.expected_output).toBe('number');
    expect(out.inputs[0]).toBe(456);
  });

  it('falls back to auto-detection when no signature is passed (backward compatible)', () => {
    const tc = withSetup(() => useTestCases());
    tc.testCases.value = [makeCase([], '123')];

    const [out] = tc.convertForBackend();

    expect(out.expected_output).toBe(123);
  });

  it('round-trips: a stored string survives load -> save', () => {
    const tc = withSetup(() => useTestCases());
    // Simulate loading a persisted str expected_output of "123".
    const loaded = tc.convertFromBackend([makeCase([], '123')]);
    tc.testCases.value = loaded;

    const [out] = tc.convertForBackend([], 'str');

    expect(out.expected_output).toBe('123');
    expect(typeof out.expected_output).toBe('string');
  });

  it('round-trips strings with quotes, backslashes and newlines without compounding escapes', () => {
    const tc = withSetup(() => useTestCases());
    const tricky = 'hi "q" C:\\dir\nnext\tline';
    let stored = makeCase([tricky, tricky], tricky);

    // Several load -> save cycles, as on repeated problem saves.
    for (let i = 0; i < 3; i++) {
      tc.testCases.value = tc.convertFromBackend([stored]);
      const [out] = tc.convertForBackend([param('str'), param('Optional[str]')], 'Any');
      stored = makeCase(out.inputs, out.expected_output);
    }

    expect(stored.inputs).toEqual([tricky, tricky]);
    expect(stored.expected_output).toBe(tricky);
  });

  it('sends the id of each stored test, also after a removal, and none for a new one', () => {
    const tc = withSetup(() => useTestCases());
    tc.loadFromBackend([11, 12, 13].map(id => ({ ...makeCase([id], id), id })));

    tc.removeTestCase(0);
    tc.addTestCase(1);

    const sent = tc.convertForBackend();
    expect(sent.map(({ id, order }) => [id, order])).toEqual([[12, 0], [13, 1], [undefined, 2]]);
    expect('id' in sent[2]).toBe(false);
  });
});

describe('inputs follow the parameters of the signature', () => {
  const stored = (id: number, inputs: unknown[]): TestCaseDisplay => ({
    ...makeCase(inputs, 0), id,
  } as TestCaseDisplay);

  function loaded(...cases: TestCaseDisplay[]) {
    const tc = withSetup(() => useTestCases());
    tc.loadFromBackend(cases, [param('int'), param('str')], 'int');
    return tc;
  }

  it('adds an empty input, and no longer names the moved values as kept', () => {
    const tc = loaded(stored(1, [1, 'a']));
    tc.insertInput(1);

    expect(tc.testCases.value[0].inputs).toEqual(['1', '', '"a"']);
    const [out] = tc.convertForBackend([param('int'), param('bool'), param('str')], 'int');
    expect(out.inputs).toEqual([1, null, 'a']);
    // The server keeps stored values by position, and "a" is at another one now
    expect(out.kept_inputs).toEqual([0]);
    expect(out.kept_expected_output).toBe(true);
  });

  it('removes an input, and no longer names the moved values as kept', () => {
    const tc = loaded(stored(1, [1, 'a']));
    tc.removeInput(0);

    expect(tc.testCases.value[0].inputs).toEqual(['"a"']);
    const [out] = tc.convertForBackend([param('str')], 'int');
    expect(out.inputs).toEqual(['a']);
    expect(out.kept_inputs).toEqual([]);
  });

  it('keeps the values before the change', () => {
    const tc = loaded(stored(1, [1, 'a']));
    tc.removeInput(1);
    expect(tc.convertForBackend([param('int')], 'int')[0].kept_inputs).toEqual([0]);
  });

  it('fills a row that is shorter than the signature up to the new input', () => {
    const tc = loaded(stored(1, [1]), stored(2, []));
    tc.insertInput(2);

    expect(tc.testCases.value.map(row => row.inputs)).toEqual([['1', '', ''], ['', '', '']]);
    const [first, second] = tc.convertForBackend([param('int'), param('str'), param('int')], 'int');
    expect(first.inputs).toEqual([1, null, null]);
    expect(first.kept_inputs).toEqual([0]);
    expect(second.kept_inputs).toEqual([]);
  });

  it('leaves a row alone that has no input at the removed position', () => {
    const tc = loaded(stored(1, [1]));
    tc.removeInput(1);
    expect(tc.testCases.value[0].inputs).toEqual(['1']);
    expect(tc.convertForBackend([param('int')], 'int')[0].kept_inputs).toEqual([0]);
  });

  it('adds and removes inputs of new rows', () => {
    const tc = loaded();
    tc.addTestCase(1);
    tc.updateParameterValue(tc.testCases.value[0], 0, '7');
    tc.insertInput(0);
    tc.removeInput(1);
    expect(tc.testCases.value[0].inputs).toEqual(['']);
  });
});
