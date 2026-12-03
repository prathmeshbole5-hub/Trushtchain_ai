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
