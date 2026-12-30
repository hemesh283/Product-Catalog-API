// Talking to the API: the token, the requests and the errors they can cause.

const TOKEN_KEY = "catalog_token";

export function getToken() {
  return sessionStorage.getItem(TOKEN_KEY);
}

export function setToken(token) {
  sessionStorage.setItem(TOKEN_KEY, token);
}

export function clearToken() {
  sessionStorage.removeItem(TOKEN_KEY);
}

export class RateLimitError extends Error {
  constructor(retryAfter, limit, windowSeconds) {
    super("Too many requests");
    this.retryAfter = retryAfter;
    this.limit = limit;
    this.windowSeconds = windowSeconds;
  }
}

export class AuthError extends Error {
  constructor(code) {
    super(code);
    this.code = code;
  }
}

function authHeaders() {
  const token = getToken();
  return token ? { Authorization: `Bearer ${token}` } : {};
}

async function throwIfSessionEnded(response) {
  if (response.status !== 401 && response.status !== 403) return;
  const body = await response.clone().json().catch(() => ({}));
  if (response.status === 401 || body.code === "account_disabled") {
    throw new AuthError(body.code);
  }
}

export async function fetchJson(url) {
  const started = performance.now();
  const response = await fetch(url, { headers: authHeaders() });
  const elapsedMs = Math.round(performance.now() - started);

  await throwIfSessionEnded(response);

  if (response.status === 429) {
    const body = await response.json().catch(() => ({}));
    const retryAfter = Number(response.headers.get("Retry-After")) || 60;
    throw new RateLimitError(retryAfter, body.limit, body.window_seconds);
  }

  if (!response.ok) {
    throw new Error(`Request failed with status ${response.status}`);
  }

  const data = await response.json();
  return { data, cache: response.headers.get("X-Cache"), elapsedMs };
}
