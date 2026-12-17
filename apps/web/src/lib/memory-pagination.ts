/* 经历列表每页最多 20 条。只有一页时，「上一页」「下一页」两个都点不了，
   摆出来只是噪音：用户会以为后面还有内容可以翻。 */
export const MEMORY_PAGE_SIZE = 20;

export type MemoryPagination = { hasPrev: boolean; hasNext: boolean; hidden: boolean };

export function memoryPagination(page: number, loadedCount: number): MemoryPagination {
  const hasPrev = page > 0;
  const hasNext = loadedCount >= MEMORY_PAGE_SIZE;
  return { hasPrev, hasNext, hidden: !hasPrev && !hasNext };
}
