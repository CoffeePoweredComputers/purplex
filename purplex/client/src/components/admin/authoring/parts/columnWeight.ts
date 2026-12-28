/** How much of a row a value of the type gets: a list or a text is longer than a number. */
export const weightOf = (type: string): number =>
  /^(list|dict|set|tuple|str)\b/i.test(type) ? 2 : 1
