/**
 * Lines of two texts that are not in the other one, in order (longest common
 * subsequence). Line numbers start at 1.
 */
export function differingLines(left: string, right: string): { left: number[]; right: number[] } {
  const a = left.trimEnd().split('\n')
  const b = right.trimEnd().split('\n')
  // common[i][j]: length of the longest common subsequence of a[i..] and b[j..]
  const common = Array.from({ length: a.length + 1 }, () => new Array<number>(b.length + 1).fill(0))
  for (let i = a.length - 1; i >= 0; i--) {
    for (let j = b.length - 1; j >= 0; j--) {
      common[i][j] = a[i] === b[j]
        ? common[i + 1][j + 1] + 1
        : Math.max(common[i + 1][j], common[i][j + 1])
    }
  }
  const result = { left: [] as number[], right: [] as number[] }
  let i = 0
  let j = 0
  while (i < a.length || j < b.length) {
    if (i < a.length && j < b.length && a[i] === b[j]) {
      i++
      j++
    } else if (j >= b.length || (i < a.length && common[i + 1][j] >= common[i][j + 1])) {
      result.left.push(++i)
    } else {
      result.right.push(++j)
    }
  }
  return result
}
