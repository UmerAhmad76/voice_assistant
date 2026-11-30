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

export async function apiRequest<T>(
  path: string,
  options: ApiRequestOptions = {},
): Promise<T> {
  const { accessToken, idempotencyKey, ...requestOptions } = options;
  const headers = new Headers(requestOptions.headers);

  if (requestOptions.body && !(requestOptions.body instanceof FormData)) {
    headers.set("Content-Type", "application/json");
  }
  if (accessToken) headers.set("Authorization", `Bearer ${accessToken}`);
  if (idempotencyKey) headers.set("Idempotency-Key", idempotencyKey);

  let response: Response;
  try {
    response = await fetch(path, {
      ...requestOptions,
      headers,
      credentials: "include",
    });
  } catch {
    throw new Error("Failed to fetch");
  }

  if (!response.ok) await throwApiError(response);

  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

export async function apiAudio(path: string, accessToken: string): Promise<Blob> {
  let response: Response;
  try {
    response = await fetch(path, {
      headers: { Authorization: `Bearer ${accessToken}` },
      credentials: "include",
    });
  } catch {
    throw new Error("Failed to fetch");
  }
  if (!response.ok) await throwApiError(response);
  return response.blob();
}
