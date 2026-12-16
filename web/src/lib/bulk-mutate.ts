import { pLimit } from "@/lib/p-limit";

/**
 * Runs a bulk mutation with bounded concurrency and counts failures per item.
 * An item fails when its op throws (the generated client throws `ApiError` on
 * 4xx/5xx). One failed item never stops or hides the others.
 */
export interface BulkMutateResult<T> {
  ok: number;
  failed: number;
  okItems: T[];
  failedItems: T[];
}

/** DELETE of a missing row is success — the file is already gone. */
export function isAlreadyGone(response: { ok: boolean; status: number }) {
  return response.ok || response.status === 404;
}

export async function bulkMutate<T>(
  items: T[],
  op: (item: T, index: number) => Promise<unknown>,
  concurrency = 8,
): Promise<BulkMutateResult<T>> {
  const succeeded = await pLimit(concurrency, items, async (item, index) => {
    try {
      await op(item, index);
      return true;
    } catch {
      return false;
    }
  });
  const okItems: T[] = [];
  const failedItems: T[] = [];
  succeeded.forEach((ok, i) => {
    if (ok) okItems.push(items[i]!);
    else failedItems.push(items[i]!);
  });
  return { ok: okItems.length, failed: failedItems.length, okItems, failedItems };
}
