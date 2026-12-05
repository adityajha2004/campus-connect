import { clearToken, getRefreshToken, getToken, saveSession } from './storage';

export const API_BASE = process.env.EXPO_PUBLIC_API_URL || 'http://localhost:4000/api/v1';

const REQUEST_TIMEOUT_MS = 15000;
let refreshInFlight: Promise<string | null> | null = null;
let onUnauthorizedHandler: (() => void) | null = null;

export function setOnUnauthorizedHandler(fn: (() => void) | null): void {
  onUnauthorizedHandler = fn;
}

export class ApiError extends Error {
  status: number;
  details: any;
  constructor(status: number, message: string, details?: any) {
    super(message);
    this.status = status;
    this.details = details;
  }
}

async function rawFetch(path: string, options: RequestInit, token: string | null): Promise<Response> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);
  try {
    const isRawBody = typeof Blob !== 'undefined' && options.body instanceof Blob;
    const headers: Record<string, string> = {
      ...(isRawBody ? {} : { 'Content-Type': 'application/json' }),
      ...(options.headers as Record<string, string>),
    };
    if (token) headers.Authorization = `Bearer ${token}`;
    return await fetch(`${API_BASE}${path}`, {
      ...options,
      headers,
      signal: options.signal || controller.signal,
    });
  } finally {
    clearTimeout(timer);
  }
}

async function performSingleFlightRefresh(): Promise<string | null> {
  if (refreshInFlight) return refreshInFlight;
  refreshInFlight = (async () => {
    try {
      const rt = await getRefreshToken();
      if (!rt) return null;
      const res = await rawFetch(
        '/auth/refresh',
        { method: 'POST', body: JSON.stringify({ refreshToken: rt }) },
        null,
      );
      if (!res.ok) {
        await clearToken();
        onUnauthorizedHandler?.();
        return null;
      }
      const data: any = await res.json();
      const nextAccess = data.accessToken || data.token;
      const nextRefresh = data.refreshToken || rt;
      if (!nextAccess) {
        await clearToken();
        onUnauthorizedHandler?.();
        return null;
      }
      await saveSession(nextAccess, nextRefresh);
      return nextAccess;
    } catch {
      return null;
    } finally {
      refreshInFlight = null;
    }
  })();
  return refreshInFlight;
}

export async function apiFetch<T>(
  path: string,
  options: RequestInit & { skipAuthRefresh?: boolean } = {},
): Promise<T> {
  const token = await getToken();
  let res = await rawFetch(path, options, token);

  if (res.status === 401 && !options.skipAuthRefresh && !path.startsWith('/auth/')) {
    const newAccess = await performSingleFlightRefresh();
    if (newAccess) {
      res = await rawFetch(path, options, newAccess);
    }
  }

  const text = await res.text();
  let data: any = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = { detail: text };
  }

  if (!res.ok) {
    if (res.status === 401 && !path.startsWith('/auth/')) {
      await clearToken();
      onUnauthorizedHandler?.();
    }
    const msg =
      data?.error?.message ||
      data?.detail?.message ||
      (typeof data?.detail === 'string' ? data.detail : null) ||
      data?.message ||
      `HTTP ${res.status}`;
    throw new ApiError(res.status, msg, data?.detail || data?.error?.details);
  }
  return data as T;
}

/** Build a query string, skipping empty values and repeating array params. */
export function qs(params: Record<string, string | number | boolean | null | undefined | string[]>): string {
  const sp = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v === undefined || v === null || v === '') continue;
    if (Array.isArray(v)) v.forEach((x) => sp.append(k, x));
    else sp.set(k, String(v));
  }
  const out = sp.toString();
  return out ? `?${out}` : '';
}

/** Upload a local image URI (from the picker) as a raw request body. */
export async function uploadImage<T>(path: string, uri: string, mimeType?: string | null): Promise<T> {
  const fileRes = await fetch(uri);
  const blob = await fileRes.blob();
  const type = mimeType || blob.type || 'image/jpeg';
  return apiFetch<T>(path, {
    method: 'POST',
    body: blob,
    headers: { 'Content-Type': type },
  });
}
