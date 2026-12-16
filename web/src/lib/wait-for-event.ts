/** Wait for one event; always remove listeners and the timeout on settlement. */
export function waitForEvent(
  target: EventTarget,
  type: string,
  opts: { signal?: AbortSignal; timeoutMs?: number; timeoutMessage?: string } = {},
): Promise<void> {
  const { signal, timeoutMs, timeoutMessage = `Timed out waiting for ${type}` } = opts;
  return new Promise<void>((resolve, reject) => {
    if (signal?.aborted) {
      reject(new DOMException("Aborted", "AbortError"));
      return;
    }
    let timer: ReturnType<typeof setTimeout> | null = null;
    const done = () => {
      target.removeEventListener(type, onEvent);
      signal?.removeEventListener("abort", onAbort);
      if (timer != null) clearTimeout(timer);
    };
    const onEvent = () => {
      done();
      resolve();
    };
    const onAbort = () => {
      done();
      reject(new DOMException("Aborted", "AbortError"));
    };
    target.addEventListener(type, onEvent);
    signal?.addEventListener("abort", onAbort);
    if (timeoutMs != null) {
      timer = setTimeout(() => {
        done();
        reject(new Error(timeoutMessage));
      }, timeoutMs);
    }
  });
}
