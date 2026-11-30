// The one place that talks to the QuickQuotation API.
//
// Every response uses the envelope {success, data} | {success: false, error: {code, message, details}}.
// The access token lives in memory only. The refresh token is kept in sessionStorage so a page reload in the same
// tab stays signed in; it is rotated on every refresh and the server ends the whole session if an old one is
// replayed. (Moving it to an HttpOnly cookie needs server support first; see the frontend README.)

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public details: unknown = null,
  ) {
    super(message);
  }
}

export interface Tokens {
  access_token: string;
  refresh_token: string;
  expires_in: number;
}

const REFRESH_KEY = "qq.refresh";
let accessToken: string | null = null;
let onSignedOut: () => void = () => {};

export function setSignedOutHandler(handler: () => void) {
  onSignedOut = handler;
}

export function storeTokens(tokens: Tokens) {
  accessToken = tokens.access_token;
  try {
    sessionStorage.setItem(REFRESH_KEY, tokens.refresh_token);
  } catch {
    /* storage unavailable: the session just won't survive a reload */
  }
}

export function clearTokens() {
  accessToken = null;
  try {
    sessionStorage.removeItem(REFRESH_KEY);
  } catch {
    /* ignore */
  }
}

export function hasRefreshToken(): boolean {
  try {
    return !!sessionStorage.getItem(REFRESH_KEY);
  } catch {
    return false;
  }
}

async function parse<T>(res: Response): Promise<T> {
  let body: { success?: boolean; data?: T; error?: { code: string; message: string; details?: unknown } } | null =
    null;
  try {
    body = await res.json();
  } catch {
    /* not JSON */
  }
  if (res.ok && body?.success) return body.data as T;
  const error = body?.error;
  throw new ApiError(res.status, error?.code ?? "NETWORK_ERROR", error?.message ?? "Something went wrong.",
    error?.details ?? null);
}

let inflight: Promise<unknown> | null = null;

/** Uses the stored refresh token to get a new access token. Every caller in the page shares one request: a refresh
 * token works once, and presenting it twice makes the server end the whole session (reuse detection). */
export function refreshSession<T = unknown>(): Promise<T | null> {
  inflight ??= doRefresh().finally(() => (inflight = null));
  return inflight as Promise<T | null>;
}

async function doRefresh(): Promise<unknown> {
  let token: string | null = null;
  try {
    token = sessionStorage.getItem(REFRESH_KEY);
  } catch {
    token = null;
  }
  if (!token) return null;
  const res = await fetch("/api/v1/showroom/auth/refresh", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ refresh_token: token }),
  });
  try {
    const data = await parse<Tokens>(res);
    storeTokens(data);
    return data;
  } catch {
    clearTokens();
    return null;
  }
}

type Options = { method?: string; body?: unknown; headers?: Record<string, string>; raw?: boolean };

export async function api<T>(path: string, options: Options = {}): Promise<T> {
  const send = () =>
    fetch(path, {
      method: options.method ?? (options.body !== undefined ? "POST" : "GET"),
      headers: {
        ...(options.body !== undefined && !(options.body instanceof FormData)
          ? { "Content-Type": "application/json" }
          : {}),
        ...(accessToken ? { Authorization: `Bearer ${accessToken}` } : {}),
        ...options.headers,
      },
      body:
        options.body === undefined
          ? undefined
          : options.body instanceof FormData
            ? options.body
            : JSON.stringify(options.body),
    });

  let res = await send();
  if (res.status === 401) {
    const code = (await res.clone().json().catch(() => null))?.error?.code;
    if (code === "TOKEN_EXPIRED" || (code === "UNAUTHORIZED" && !accessToken && hasRefreshToken())) {
      if ((await refreshSession()) !== null) res = await send();
    }
    if (res.status === 401) {
      clearTokens();
      onSignedOut();
    }
  }
  if (options.raw) {
    if (!res.ok) await parse(res);
    return res as unknown as T;
  }
  return parse<T>(res);
}

export interface Page<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
  pages: number;
}
