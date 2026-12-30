/**
 * Helpers for the authoring panel (components/admin/authoring): a pinned
 * pane beside numbered tabs. Only the open tab is on the page.
 */

import { expect, Page } from '@playwright/test';

export type Section =
  | 'basics' | 'function' | 'tests' | 'hints' | 'levels' | 'bug' | 'probes' | 'claim'
  | 'stimulus' | 'question';

export const authoring = {
  panel: '[data-testid="authoring-panel"]',
  save: '[data-testid="authoring-save"]',
  status: '[data-testid="authoring-save-status"]',
  testRow: '[data-testid^="test-row-"]',
};

export async function waitForPanel(page: Page) {
  await page.locator(authoring.panel).waitFor({ state: 'visible', timeout: 15000 });
}

/** Open a tab; `function` shows the pane and puts the focus in it. */
export async function openTab(page: Page, section: Section) {
  await page.getByTestId(`authoring-tab-${section}`).click();
  if (section !== 'function') {
    await expect(page.getByTestId(`authoring-section-${section}`)).toBeVisible();
  }
}

export interface Signature {
  name: string;
  /** Name and canonical type, such as ['nums', 'list[int]'] */
  params?: [string, string][];
  returns: string;
}

/** Write a signature in the form, opening it first if it is closed. */
export async function setSignature(page: Page, { name, params = [], returns }: Signature) {
  if (await page.getByTestId('signature-edit').isVisible()) {
    await page.getByTestId('signature-edit').click();
  }
  await page.getByTestId('signature-name').fill(name);
  const rows = page.locator('[data-testid^="signature-param-"][data-testid$="-name"]');
  while (await rows.count() > params.length) {
    const before = await rows.count();
    await page.getByTestId(`signature-param-${before - 1}-remove`).click();
    await expect(rows).toHaveCount(before - 1);
  }
  for (const [i, [param, type]] of params.entries()) {
    if (await rows.count() <= i) {
      await page.getByTestId('signature-add').click();
      await expect(rows).toHaveCount(i + 1);
    }
    await page.getByTestId(`signature-param-${i}-name`).fill(param);
    await page.getByTestId(`signature-param-${i}-type`).selectOption(type);
  }
  await page.getByTestId('signature-return').selectOption(returns);
}

/** Put text in a code editor through Ace itself, which does not indent it. */
export async function setCode(page: Page, field: 'reference_solution' | 'buggy_code', text: string) {
  const editor = page.locator(`#${field} .ace_editor`);
  await editor.waitFor({ state: 'visible' });
  await editor.evaluate((element, value) => {
    (element as unknown as { env: { editor: { setValue: (text: string, at: number) => void } } })
      .env.editor.setValue(value, -1);
  }, text);
}

/** Type code with the keyboard, as an author does. */
export async function typeCode(page: Page, field: 'reference_solution' | 'buggy_code', text: string) {
  await page.locator(`#${field} .ace_editor`).click();
  await page.keyboard.press('Control+a');
  await page.keyboard.press('Backspace');
  await page.keyboard.type(text, { delay: 10 });
}

/** Add a test in the open Tests tab. */
export async function addTest(page: Page, inputs: string[], expected: string) {
  const index = await page.locator(authoring.testRow).count();
  await page.getByTestId('tests-add').click();
  for (const [i, input] of inputs.entries()) {
    await page.getByTestId(`test-${index}-input-${i}`).fill(input);
  }
  await page.getByTestId(`test-${index}-expected`).fill(expected);
}

/** Fill in a call, a cell per parameter: the first question, a counterexample or a tried question. */
export async function fillCall(
  page: Page, call: 'default-probe' | 'counterexample' | 'try-question', values: string[],
) {
  for (const [i, value] of values.entries()) {
    await page.getByTestId(`${call}-${i}`).fill(value);
  }
}

/** Fill in a row of the call table a Prompt problem shows, adding it if it is not there. */
export async function fillShownCall(page: Page, index: number, inputs: string[], returned?: string) {
  if (!await page.getByTestId(`call-row-${index}`).isVisible()) {
    await page.getByTestId('calls-add').click();
  }
  for (const [i, input] of inputs.entries()) {
    await page.getByTestId(`call-${index}-input-${i}`).fill(input);
  }
  if (returned !== undefined) {
    await page.getByTestId(`call-${index}-return`).fill(returned);
  }
}

/** Whether nothing of the page is outside the window. */
export async function fitsWindow(page: Page): Promise<boolean> {
  return page.evaluate(() => {
    const { scrollHeight, scrollWidth } = document.documentElement;
    return scrollHeight <= window.innerHeight && scrollWidth <= window.innerWidth;
  });
}

/** The values in the cells of a test: its inputs and the expected output. */
export async function testValues(page: Page, index: number): Promise<string[]> {
  return page.getByTestId(`test-row-${index}`).locator('input.au-mono').evaluateAll(
    (inputs) => inputs.map((input) => (input as HTMLInputElement).value),
  );
}

/** Press Save and return the server's answer to the problem's request. */
export async function save(page: Page, method: 'POST' | 'PUT') {
  const saved = page.waitForResponse(
    (response) => response.request().method() === method
      && /\/api\/(admin|instructor)\/problems\/([^/]+\/)?$/.test(response.url()),
    { timeout: 20000 },
  );
  await page.locator(authoring.save).click();
  const response = await saved;
  return { status: response.status(), data: await response.json() };
}

/** Save a new problem and wait until the page is at its address. */
export async function saveNew(page: Page) {
  const { status, data } = await save(page, 'POST');
  expect(status, JSON.stringify(data)).toBe(201);
  await page.waitForURL(`**/problems/${data.slug}/edit`);
  await expect(page.locator(authoring.status)).toHaveText('No changes');
  return data;
}
