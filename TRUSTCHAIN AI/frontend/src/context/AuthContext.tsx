import React, { createContext, useContext, useEffect, useState } from 'react';
import {
  cachedFetchJson,
  invalidateApiCache,
  resolveApiUrl,
  setApiCacheUserScope,
} from '../services/apiBase';

export interface OrgMembership {
  organization_id: string;
  name: string;
  slug: string;
  role: string;
  retention_days: number;
}

export interface UserProfile {
  id: string;
  email: string;
  full_name: string;
  is_super_admin: boolean;
  onboarding_completed?: boolean;
  onboarding_skipped?: boolean;
  onboarding_step?: number;
  organizations: OrgMembership[];
}

interface AuthContextValue {
  user: UserProfile | null;
  activeOrgId: string;
  activeRole: string;
  loading: boolean;
  setActiveOrgId: (orgId: string) => void;
  login: (email: string, password: string) => Promise<void>;
  register: (email: string, fullName: string, password: string, orgName?: string) => Promise<void>;
  logout: () => Promise<void>;
  refreshProfile: () => Promise<void>;
  markOnboardingState: (patch: {
    onboarding_completed?: boolean;
    onboarding_skipped?: boolean;
    onboarding_step?: number;
  }) => void;
}

const AuthContext = createContext<AuthContextValue | null>(null);

function getCookie(name: string): string | null {
  const m = document.cookie.match(new RegExp('(?:^|; )' + name + '=([^;]*)'));
  return m ? decodeURIComponent(m[1]) : null;
}

// Install global fetch wrapper once so all /api calls carry credentials, org header, and CSRF token
let fetchWrapped = false;
function ensureFetchWrapper() {
  if (fetchWrapped) return;
  fetchWrapped = true;
  const origFetch = window.fetch.bind(window);
  const configuredOrigin = resolveApiUrl('/api').replace(/\/api$/, '');
  const isApiUrl = (rawUrl: string): boolean => {
    if (
      rawUrl.startsWith('/api') ||
      rawUrl.startsWith('/metrics') ||
      rawUrl.startsWith('/health') ||
      rawUrl.startsWith('/ready')
    ) {
      return true;
    }
    if (
      configuredOrigin &&
      (rawUrl.startsWith(`${configuredOrigin}/api`) ||
        rawUrl.startsWith(`${configuredOrigin}/metrics`) ||
        rawUrl.startsWith(`${configuredOrigin}/health`) ||
        rawUrl.startsWith(`${configuredOrigin}/ready`))
    ) {
      return true;
    }
    return false;
  };
  window.fetch = (input: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
    if (isApiUrl(url)) {
      const method = (init?.method || (input instanceof Request ? input.method : 'GET')).toUpperCase();
      if (method !== 'GET' && method !== 'HEAD' && method !== 'OPTIONS') {
        invalidateApiCache();
      }
      const targetInput =
        typeof input === 'string'
          ? url.startsWith('/')
            ? resolveApiUrl(url)
            : url
          : input instanceof URL
            ? input
            : new Request(resolveApiUrl(new URL(input.url, window.location.origin).pathname + new URL(input.url, window.location.origin).search), input);
      const headers = new Headers(init?.headers || {});
      const orgId = localStorage.getItem('tc_active_org_id');
      if (orgId && !headers.has('X-Organization-Id')) {
        headers.set('X-Organization-Id', orgId);
      }
      const csrf = getCookie('tc_csrf_token') || localStorage.getItem('tc_csrf_token');
      if (csrf && !headers.has('X-CSRF-Token')) {
        headers.set('X-CSRF-Token', csrf);
      }
      const token = localStorage.getItem('tc_access_token');
      if (token && !headers.has('Authorization')) {
        headers.set('Authorization', `Bearer ${token}`);
      }
      return origFetch(targetInput, { ...init, headers, credentials: 'include' });
    }
    return origFetch(input, init);
  };
}

ensureFetchWrapper();

function hasSessionHint(): boolean {
  if (typeof window === 'undefined') return false;
  return Boolean(
    localStorage.getItem('tc_access_token') ||
      localStorage.getItem('tc_csrf_token') ||
      getCookie('tc_csrf_token')
  );
}

export const AuthProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [user, setUser] = useState<UserProfile | null>(null);
  const [activeOrgId, setActiveOrgIdState] = useState<string>(
    () => localStorage.getItem('tc_active_org_id') || ''
  );
  const [loading, setLoading] = useState<boolean>(() => hasSessionHint());

  const setActiveOrgId = (orgId: string) => {
    localStorage.setItem('tc_active_org_id', orgId);
    invalidateApiCache();
    setActiveOrgIdState(orgId);
  };

  const refreshProfile = async () => {
    if (!hasSessionHint()) {
      setApiCacheUserScope('');
      setUser(null);
      setLoading(false);
      return;
    }
    try {
      const profile = await cachedFetchJson<UserProfile>('/api/auth/me', {
        ttlMs: 10_000,
        forceRefresh: true,
      });
      setApiCacheUserScope(profile.id);
      setUser(profile);
      if (profile.organizations.length > 0) {
        const stored = localStorage.getItem('tc_active_org_id');
        const valid = profile.organizations.some((o) => o.organization_id === stored);
        if (!valid) {
          setActiveOrgId(profile.organizations[0].organization_id);
        }
      }
    } catch {
      localStorage.removeItem('tc_access_token');
      localStorage.removeItem('tc_csrf_token');
      setApiCacheUserScope('');
      invalidateApiCache();
      setUser(null);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (hasSessionHint()) {
      void refreshProfile();
    } else {
      setLoading(false);
    }
  }, []);

  const login = async (email: string, password: string) => {
    const res = await fetch('/api/auth/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ email, password }),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(
        err.detail ||
          (res.status >= 500
            ? `Authentication service unavailable (HTTP ${res.status}).`
            : 'Login failed')
      );
    }
    const data = await res.json();
    if (data.access_token) localStorage.setItem('tc_access_token', data.access_token);
    if (data.csrf_token) localStorage.setItem('tc_csrf_token', data.csrf_token);
    setApiCacheUserScope(data.user?.id || '');
    invalidateApiCache();
    setUser(data.user);
    if (data.user.organizations?.length > 0) {
      setActiveOrgId(data.user.organizations[0].organization_id);
    }
  };

  const register = async (
    email: string,
    fullName: string,
    password: string,
    orgName?: string
  ) => {
    const res = await fetch('/api/auth/register', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        email,
        full_name: fullName,
        password,
        organization_name: orgName || null,
      }),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(
        err.detail ||
          (res.status >= 500
            ? `Authentication service unavailable (HTTP ${res.status}).`
            : 'Registration failed')
      );
    }
    const data = await res.json();
    if (data.access_token) localStorage.setItem('tc_access_token', data.access_token);
    if (data.csrf_token) localStorage.setItem('tc_csrf_token', data.csrf_token);
    setApiCacheUserScope(data.user?.id || '');
    invalidateApiCache();
    setUser(data.user);
    if (data.user.organizations?.length > 0) {
      setActiveOrgId(data.user.organizations[0].organization_id);
    }
  };

  const logout = async () => {
    try {
      await fetch('/api/auth/logout', { method: 'POST' });
    } finally {
      localStorage.removeItem('tc_access_token');
      localStorage.removeItem('tc_csrf_token');
      localStorage.removeItem('tc_active_org_id');
      setApiCacheUserScope('');
      invalidateApiCache();
      setUser(null);
    }
  };

  const markOnboardingState = (patch: {
    onboarding_completed?: boolean;
    onboarding_skipped?: boolean;
    onboarding_step?: number;
  }) => {
    setUser((prev) => (prev ? { ...prev, ...patch } : prev));
  };

  const activeRole =
    user?.organizations.find((o) => o.organization_id === activeOrgId)?.role ||
    (user?.is_super_admin ? 'Super Admin' : 'Viewer');

  return (
    <AuthContext.Provider
      value={{
        user,
        activeOrgId,
        activeRole,
        loading,
        setActiveOrgId,
        login,
        register,
        logout,
        refreshProfile,
        markOnboardingState,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
};

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error('useAuth must be used inside AuthProvider');
  return ctx;
}
