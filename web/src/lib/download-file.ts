/** Save the response of a GET request as a file. It throws when the request fails. */
export async function downloadFile(path: string, fallbackName: string): Promise<void> {
  // Same base-URL rule as the typed client and SSE: a bare relative path
  // hits the wrong origin in split-origin deploys.
  const base = process.env.NEXT_PUBLIC_API_URL || "";
  const response = await fetch(`${base}${path}`, { credentials: "include" });
  if (!response.ok) throw new Error(`Download failed (${response.status})`);
  const name = response.headers.get("Content-Disposition")?.match(/filename="([^"]+)"/)?.[1];
  saveBlob(await response.blob(), name ?? fallbackName);
}

/** Save data that the page already has as a file. */
export function saveBlob(blob: Blob, name: string): void {
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = name;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(url);
}
