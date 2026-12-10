export async function settleInBatches<T, R>(
  items: readonly T[],
  limit: number,
  run: (item: T) => Promise<R>,
): Promise<PromiseSettledResult<R>[]> {
  if (!Number.isSafeInteger(limit) || limit < 1) throw new Error("Invalid batch size");
  const results: PromiseSettledResult<R>[] = [];
  for (let start = 0; start < items.length; start += limit) {
    results.push(...await Promise.allSettled(items.slice(start, start + limit).map(run)));
  }
  return results;
}
