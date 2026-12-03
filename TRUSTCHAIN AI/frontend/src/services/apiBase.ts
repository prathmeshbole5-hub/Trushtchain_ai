const RAW_API_BASE = (import.meta.env.VITE_API_BASE_URL || '').trim().replace(/\/+$/, '');

export const API_ORIGIN = RAW_API_BASE;

export function resolveApiUrl(path: string): string {
  if (!RAW_API_BASE) return path;
  if (
    path.startsWith('/api') ||
    path.startsWith('/metrics') ||
    path.startsWith('/health') ||
    path.startsWith('/ready')
  ) {
    return `${RAW_API_BASE}${path}`;
  }
  return path;
}

export function getApiBaseUrl(): string {
  return resolveApiUrl('/api');
}

export async function downloadApiFile(path: string, fallbackFilename: string): Promise<void> {
  const res = await fetch(path);
  if (!res.ok) {
    let message = `Download failed (${res.status})`;
    try {
      const err = await res.json();
      if (err?.detail) {
        message = typeof err.detail === 'string' ? err.detail : JSON.stringify(err.detail);
      }
    } catch {
      // ignore non-JSON error body
    }
    throw new Error(message);
  }

  const blob = await res.blob();
  const disposition = res.headers.get('Content-Disposition') || '';
  const match = disposition.match(/filename="?([^";\n]+)"?/i);
  const filename = match?.[1] || fallbackFilename;

  const objectUrl = URL.createObjectURL(blob);
  try {
    const a = document.createElement('a');
    a.href = objectUrl;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
  } finally {
    URL.revokeObjectURL(objectUrl);
  }
}
