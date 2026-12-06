import { resolveApiUrl } from './apiBase';

export interface SseSubscriptionOptions {
  url: string;
  onEvent: (eventName: string, data: any, eventId?: string) => void;
  onPollFallback?: () => Promise<boolean> | boolean;
  onFatalError?: (message: string) => void;
  pollIntervalMs?: number;
  maxReconnectAttempts?: number;
  terminalEvents?: string[];
}

const DEFAULT_TERMINAL_EVENTS = [
  'audit_completed',
  'audit_failed',
  'investigation_completed',
  'investigation_failed',
  'investigation_cancelled',
];

function getCookieValue(name: string): string | null {
  if (typeof document === 'undefined') return null;
  const match = document.cookie.match(new RegExp('(?:^|; )' + name + '=([^;]*)'));
  return match ? decodeURIComponent(match[1]) : null;
}

function buildSseHeaders(lastEventId: string | null): Headers {
  const headers = new Headers({
    Accept: 'text/event-stream',
    'Cache-Control': 'no-cache',
  });
  if (typeof window !== 'undefined') {
    const token = window.localStorage.getItem('tc_access_token');
    if (token) {
      headers.set('Authorization', `Bearer ${token}`);
    }
    const orgId = window.localStorage.getItem('tc_active_org_id');
    if (orgId) {
      headers.set('X-Organization-Id', orgId);
    }
    const csrf = getCookieValue('tc_csrf_token') || window.localStorage.getItem('tc_csrf_token');
    if (csrf) {
      headers.set('X-CSRF-Token', csrf);
    }
  }
  if (lastEventId) {
    headers.set('Last-Event-ID', lastEventId);
  }
  return headers;
}

function parseSseBlock(rawBlock: string): { id?: string; event: string; data: string } | null {
  let eventName = 'message';
  let eventId: string | undefined;
  const dataLines: string[] = [];

  for (const rawLine of rawBlock.split(/\r?\n/)) {
    if (!rawLine || rawLine.startsWith(':')) {
      // Empty line or SSE keep-alive comment (e.g. ": keep-alive")
      continue;
    }
    const colonIdx = rawLine.indexOf(':');
    const field = colonIdx === -1 ? rawLine : rawLine.slice(0, colonIdx);
    const val = colonIdx === -1 ? '' : rawLine.slice(colonIdx + 1).replace(/^ /, '');
    if (field === 'event') {
      eventName = val || 'message';
    } else if (field === 'data') {
      dataLines.push(val);
    } else if (field === 'id') {
      eventId = val;
    }
  }

  if (dataLines.length === 0 && !eventId && eventName === 'message') {
    return null;
  }
  return { id: eventId, event: eventName, data: dataLines.join('\n') };
}

/**
 * Authenticated Server-Sent Events client backed by fetch() + ReadableStream.
 * Preserves Authorization, X-Organization-Id, X-CSRF-Token, cookies, Last-Event-ID replay,
 * 20s keep-alive comments, AbortController cancellation, and safe status-poll fallback.
 */
export function subscribeSseStream(options: SseSubscriptionOptions): () => void {
  const {
    url,
    onEvent,
    onPollFallback,
    onFatalError,
    pollIntervalMs = 2500,
    maxReconnectAttempts = 6,
    terminalEvents = DEFAULT_TERMINAL_EVENTS,
  } = options;

  let stopped = false;
  let lastEventId: string | null = null;
  let activeController: AbortController | null = null;
  let reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  let pollTimer: ReturnType<typeof setTimeout> | null = null;
  let reconnectAttempt = 0;

  const stop = () => {
    stopped = true;
    if (reconnectTimer) {
      clearTimeout(reconnectTimer);
      reconnectTimer = null;
    }
    if (pollTimer) {
      clearTimeout(pollTimer);
      pollTimer = null;
    }
    if (activeController) {
      activeController.abort();
      activeController = null;
    }
  };

  const runPollCheck = async (): Promise<boolean> => {
    if (!onPollFallback || stopped) return false;
    try {
      const done = await onPollFallback();
      if (done) {
        stop();
        return true;
      }
    } catch {
      // Transient poll error; caller continues waiting for stream or next poll
    }
    return false;
  };

  const schedulePollLoop = () => {
    if (stopped || !onPollFallback || pollTimer) return;
    pollTimer = setTimeout(async () => {
      pollTimer = null;
      const done = await runPollCheck();
      if (!done && !stopped) {
        schedulePollLoop();
      }
    }, pollIntervalMs);
  };

  const connect = async () => {
    if (stopped) return;
    const controller = new AbortController();
    activeController = controller;
    const targetUrl = resolveApiUrl(url);

    try {
      const res = await fetch(targetUrl, {
        method: 'GET',
        headers: buildSseHeaders(lastEventId),
        credentials: 'include',
        signal: controller.signal,
      });

      if (stopped) return;

      if (!res.ok) {
        let detail = `Stream request failed (${res.status})`;
        try {
          const errJson = await res.json();
          if (errJson?.detail) {
            detail = typeof errJson.detail === 'string' ? errJson.detail : JSON.stringify(errJson.detail);
          }
        } catch {
          // ignore non-JSON error bodies
        }
        // Auth/permission/not-found errors are fatal unless poll resolves terminal state
        if (res.status === 401 || res.status === 403 || res.status === 404) {
          const done = await runPollCheck();
          if (!done && !stopped) {
            onFatalError?.(detail);
            stop();
          }
          return;
        }
        throw new Error(detail);
      }

      if (!res.body) {
        schedulePollLoop();
        throw new Error('ReadableStream body unavailable');
      }

      reconnectAttempt = 0;
      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buffer = '';

      while (!stopped) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });

        // Split complete SSE frames separated by blank line (\r\n\r\n or \n\n)
        let sepMatch: RegExpExecArray | null;
        while ((sepMatch = /\r?\n\r?\n/.exec(buffer)) !== null) {
          const rawBlock = buffer.slice(0, sepMatch.index);
          buffer = buffer.slice(sepMatch.index + sepMatch[0].length);

          const parsed = parseSseBlock(rawBlock);
          if (!parsed) continue;
          if (parsed.id) {
            lastEventId = parsed.id;
          }
          let payload: any = parsed.data;
          try {
            payload = JSON.parse(parsed.data);
          } catch {
            // Keep string payload if non-JSON
          }
          onEvent(parsed.event, payload, parsed.id);
          if (terminalEvents.includes(parsed.event)) {
            stop();
            await reader.cancel().catch(() => {});
            return;
          }
        }
      }
    } catch (err) {
      if (stopped || (err instanceof DOMException && err.name === 'AbortError')) {
        return;
      }
    } finally {
      if (activeController === controller) {
        activeController = null;
      }
    }

    if (stopped) return;

    // Stream ended/dropped before a terminal event -> poll immediately + retry with Last-Event-ID
    const terminalFromPoll = await runPollCheck();
    if (terminalFromPoll || stopped) return;

    reconnectAttempt += 1;
    if (reconnectAttempt <= maxReconnectAttempts) {
      const delayMs = Math.min(reconnectAttempt, 5) * 1000;
      reconnectTimer = setTimeout(() => {
        reconnectTimer = null;
        void connect();
      }, delayMs);
    } else {
      schedulePollLoop();
    }
  };

  void connect();
  return stop;
}
