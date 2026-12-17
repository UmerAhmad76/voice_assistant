type ApiRequestOptions = RequestInit & {
  accessToken?: string;
  idempotencyKey?: string;
};

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

async function throwApiError(response: Response): Promise<never> {
  const body = await response.text();
  let message = `Request failed (${response.status} ${response.statusText})`;
  if (body && response.headers.get("content-type")?.includes("json")) {
    let parsed: unknown;
    try {
      parsed = JSON.parse(body);
    } catch (parseError) {
      if (!(parseError instanceof SyntaxError)) throw parseError;
      parsed = null;
    }
    if (typeof parsed === "object" && parsed !== null) {
      if ("error" in parsed) {
        const apiError = parsed.error;
        if (
          typeof apiError === "object" &&
          apiError !== null &&
          "message" in apiError &&
          typeof apiError.message === "string"
        ) {
          message = apiError.message;
        }
      } else if ("detail" in parsed && typeof parsed.detail === "string") {
        message = parsed.detail;
      }
    }
  }
  throw new ApiError(message, response.status);
}

type Session = { access_token: string };
let currentAccessToken = "";
let refreshInFlight: Promise<Session> | null = null;

export function setSessionToken(token: string): void {
  currentAccessToken = token;
}

// Refresh tokens rotate on the server. Share a single in-flight refresh even
// under React StrictMode and concurrent requests; otherwise reuse revokes the family.
export function refreshSession<T extends Session>(): Promise<T> {
  if (!refreshInFlight) {
    refreshInFlight = fetch("/api/v1/auth/refresh", {
      method: "POST", credentials: "include",
    }).then(async response => {
      if (!response.ok) await throwApiError(response);
      const session = await response.json() as Session;
      currentAccessToken = session.access_token;
      return session;
    }).finally(() => { refreshInFlight = null; });
  }
  return refreshInFlight as Promise<T>;
}

async function authorizedFetch(path: string, options: ApiRequestOptions): Promise<Response> {
  const { accessToken, idempotencyKey, ...requestOptions } = options;
  const headers = new Headers(requestOptions.headers);
  if (requestOptions.body && !(requestOptions.body instanceof FormData)) {
    headers.set("Content-Type", "application/json");
  }
  if (idempotencyKey) headers.set("Idempotency-Key", idempotencyKey);
  const used = accessToken ? (currentAccessToken || accessToken) : "";
  if (used) headers.set("Authorization", `Bearer ${used}`);
  const send = () => fetch(path, {...requestOptions, headers, credentials: "include"});
  let response = await send();
  if (response.status === 401 && used) {
    // Another request may already have rotated the token.
    const token = currentAccessToken && currentAccessToken !== used
      ? currentAccessToken : (await refreshSession<Session>()).access_token;
    headers.set("Authorization", `Bearer ${token}`);
    response = await send();
  }
  if (!response.ok) await throwApiError(response);
  return response;
}

export async function apiRequest<T>(path: string, options: ApiRequestOptions = {}): Promise<T> {
  const response = await authorizedFetch(path, options);
  if (response.status === 204) return undefined as T;
  return await response.json() as T;
}

export async function apiAudio(path: string, accessToken: string): Promise<Blob> {
  return (await authorizedFetch(path, {accessToken})).blob();
}
