import { describe, expect, it } from 'vitest';
import { autoDetectAndConvert, convertWithDeclaredType, formatValueForInput, pythonTypes } from '../typeSystem';

/**
 * Tests for convertWithDeclaredType — the type-aware conversion that closes the
 * #136 class of bug: a str-typed field whose text looks numeric must NOT be
 * coerced to a number.
 */
describe('convertWithDeclaredType', () => {
  describe('str-typed fields are taken as string literals', () => {
    it('keeps an unquoted numeric string as a string', () => {
      const result = convertWithDeclaredType('123', 'str');
      expect(result).toBe('123');
      expect(typeof result).toBe('string');
    });

    it('preserves leading zeros (007 stays "007", not 7)', () => {
      expect(convertWithDeclaredType('007', 'str')).toBe('007');
    });

    it('strips optional surrounding quotes', () => {
      expect(convertWithDeclaredType('"123"', 'str')).toBe('123');
      expect(convertWithDeclaredType("'hello'", 'str')).toBe('hello');
    });

    it('keeps a json-looking string as a string', () => {
      expect(convertWithDeclaredType('true', 'str')).toBe('true');
      expect(convertWithDeclaredType('[1, 2]', 'str')).toBe('[1, 2]');
    });
  });

  describe('non-str declared types keep auto-detection', () => {
    it('converts a numeric string to int for an int field', () => {
      const result = convertWithDeclaredType('123', 'int');
      expect(result).toBe(123);
      expect(typeof result).toBe('number');
    });

    it('converts to float for a float field', () => {
      expect(convertWithDeclaredType('3.14', 'float')).toBe(3.14);
    });

    it('converts to bool for a bool field', () => {
      expect(convertWithDeclaredType('true', 'bool')).toBe(true);
    });

    it('converts to a list for a list field', () => {
      expect(convertWithDeclaredType('[1, 2]', 'list')).toEqual([1, 2]);
    });
  });

  describe('Any / unknown falls back to auto-detection (backward compatible)', () => {
    it('auto-detects a numeric string as int when type is Any', () => {
      expect(convertWithDeclaredType('123', 'Any')).toBe(123);
    });

    it('auto-detects when type is empty', () => {
      expect(convertWithDeclaredType('123', '')).toBe(123);
    });
  });
});

/**
 * The admin editor displays a stored string with formatValueForInput
 * (JSON.stringify) and saves it with the str converter, so saving must be the
 * exact inverse of displaying. Otherwise escapes compound on every save
 * (`hi "q"` -> `hi \\"q\\"` -> ...).
 */
describe('string round-trip: convert(formatValueForInput(s)) === s', () => {
  const samples: string[] = [
    '',
    'hello',
    'hi "q" x',
    "it's",
    'back\\slash',
    'C:\\path\\to',
    'ends with backslash \\',
    'line1\nline2',
    'tab\there',
    'carriage\rreturn',
    'unicode \u00e9 \u4e2d \u{1F600}',
    '"',
    '""',
    "'",
    '\\"',
    '123',
    '007',
    'True',
    'None',
    '[1, 2]',
    '{"a": 1}',
    '  padded  ',
  ];

  it.each(samples)('declared str: %j', (s) => {
    expect(convertWithDeclaredType(formatValueForInput(s), 'str')).toBe(s);
  });

  it.each(samples)('auto-detected (Any): %j', (s) => {
    expect(convertWithDeclaredType(formatValueForInput(s), 'Any')).toBe(s);
    expect(autoDetectAndConvert(formatValueForInput(s))).toBe(s);
  });

  it.each(samples)('Optional[str]: %j', (s) => {
    expect(convertWithDeclaredType(formatValueForInput(s), 'Optional[str]')).toBe(s);
  });

  it.each(samples)('repeated load -> save cycles are stable: %j', (s) => {
    let value = s;
    for (let i = 0; i < 5; i++) {
      value = convertWithDeclaredType(formatValueForInput(value), 'str') as string;
    }
    expect(value).toBe(s);
  });
});

describe('str converter keeps accepting hand-typed values', () => {
  it('falls back to stripping the quotes when the text is not a JSON string', () => {
    expect(pythonTypes.str.convert('"C:\\path"')).toBe('C:\\path');
    expect(pythonTypes.str.convert('"hi "q" x"')).toBe('hi "q" x');
  });

  it('decodes a JSON string literal', () => {
    expect(pythonTypes.str.convert('"a\\"b"')).toBe('a"b');
    expect(pythonTypes.str.convert('"a\\nb"')).toBe('a\nb');
  });

  it("unescapes only \\' and \\\\ in single-quoted values", () => {
    expect(pythonTypes.str.convert("'it\\'s'")).toBe("it's");
    expect(pythonTypes.str.convert("'a\\\\b'")).toBe('a\\b');
    expect(pythonTypes.str.convert("'a\\nb'")).toBe('a\\nb');
  });

  it('leaves unquoted text unchanged', () => {
    expect(pythonTypes.str.convert('hello "world"')).toBe('hello "world"');
  });
});
