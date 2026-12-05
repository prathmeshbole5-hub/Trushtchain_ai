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

interface CacheEntry {
  expiresAt: number;
  data: unknown;
}

const getResponseCache = new Map<string, CacheEntry>();
const inflightRequests = new Map<string, Promise<unknown>>();
let currentUserCacheScope = '';
let cacheGeneration = 0;

export function setApiCacheUserScope(userId: string): void {
  const next = userId || '';
  if (currentUserCacheScope !== next) {
    currentUserCacheScope = next;
    cacheGeneration += 1;
    getResponseCache.clear();
    inflightRequests.clear();
  }
}

function buildCacheKey(url: string): string {
  const orgId = typeof window !== 'undefined' ? window.localStorage.getItem('tc_active_org_id') || '' : '';
  return `${currentUserCacheScope}:${orgId}:${url}`;
}

export function invalidateApiCache(urlPrefix?: string): void {
  cacheGeneration += 1;
  if (!urlPrefix) {
    getResponseCache.clear();
    inflightRequests.clear();
    return;
  }
  for (const key of Array.from(getResponseCache.keys())) {
    const parts = key.split(':');
    const urlPart = parts.slice(2).join(':');
    if (urlPart.includes(urlPrefix)) {
      getResponseCache.delete(key);
    }
  }
  for (const key of Array.from(inflightRequests.keys())) {
    const parts = key.split(':');
    const urlPart = parts.slice(2).join(':');
    if (urlPart.includes(urlPrefix)) {
      inflightRequests.delete(key);
    }
  }
}

export async function parseJsonError(res: Response, fallbackPrefix = 'Request failed'): Promise<never> {
  let message = `${fallbackPrefix} (${res.status})`;
  try {
    const err = await res.json();
    if (err?.detail) {
      message = typeof err.detail === 'string' ? err.detail : JSON.stringify(err.detail);
    }
  } catch {
    // ignore JSON parse errors
  }
  throw new Error(message);
}

export async function cachedFetchJson<T>(
  url: string,
  options?: { ttlMs?: number; forceRefresh?: boolean; signal?: AbortSignal }
): Promise<T> {
  const ttlMs = options?.ttlMs ?? 20_000;
  const forceRefresh = Boolean(options?.forceRefresh);
  const key = buildCacheKey(url);
  const now = Date.now();

  if (!forceRefresh && ttlMs > 0) {
    const hit = getResponseCache.get(key);
    if (hit && hit.expiresAt > now) {
      return hit.data as T;
    }
  }

  let pending = inflightRequests.get(key);
  if (!pending) {
    const startGen = cacheGeneration;
    pending = (async () => {
      const res = await fetch(url);
      if (!res.ok) {
        return parseJsonError(res);
      }
      const data = await res.json();
      if (startGen === cacheGeneration && ttlMs > 0) {
        getResponseCache.set(key, { expiresAt: Date.now() + ttlMs, data });
      }
      return data;
    })().finally(() => {
      if (inflightRequests.get(key) === pending) {
        inflightRequests.delete(key);
      }
    });
    inflightRequests.set(key, pending);
  }

  if (!options?.signal) {
    return pending as Promise<T>;
  }

  if (options.signal.aborted) {
    throw new DOMException('The operation was aborted.', 'AbortError');
  }

  return new Promise<T>((resolve, reject) => {
    const onAbort = () => reject(new DOMException('The operation was aborted.', 'AbortError'));
    options.signal?.addEventListener('abort', onAbort, { once: true });
    pending!.then(
      (val) => {
        options.signal?.removeEventListener('abort', onAbort);
        resolve(val as T);
      },
      (err) => {
        options.signal?.removeEventListener('abort', onAbort);
        reject(err);
      }
    );
  });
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
