import type { components } from "./schema";

export type Schema = components["schemas"];

interface ApiEnvelope<T> {
  success: boolean;
  data: T;
  error: { code: string; message: string; details?: { field: string; rule: string }[] } | null;
  meta: { request_id?: string; total?: number } | null;
}

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
    readonly details: { field: string; rule: string }[] = [],
    readonly requestId?: string,
  ) {
    super(message);
  }
}

export async function api<T>(path: string, options: {
  method?: "POST" | "PATCH" | "DELETE";
  body?: unknown;
  token?: string;
  signal?: AbortSignal;
  headers?: Record<string, string>;
} = {}) {
  const { body, token, headers, method, signal } = options;
  const raw = body instanceof Blob;
  const response = await fetch("/api/v1" + path, {
    method,
    signal,
    headers: {
      Accept: "application/json",
      ...(body !== undefined && { "Content-Type": raw ? body.type : "application/json" }),
      ...(token && { Authorization: "Bearer " + token }),
      ...headers,
    },
    body: body === undefined ? undefined : raw ? body : JSON.stringify(body),
  });
  if (response.status === 401 && token) {
    window.dispatchEvent(new CustomEvent("konvoy:unauthorized", { detail: token }));
  }
  const result = await response.json().catch(() => null) as ApiEnvelope<T> | null;
  if (!response.ok || !result?.success) {
    const error = result?.error;
    const messages: Record<string, string> = {
      UNAUTHORIZED: token ? "Oturumunuz sona erdi." : "Giriş bilgilerini veya doğrulama kodunu kontrol edin.",
      FORBIDDEN: "Bu işlem için yetkiniz yok.",
      NOT_FOUND: "Kayıt bulunamadı.",
      CONCURRENT_MODIFICATION: "Bu kayıt başka bir kullanıcı tarafından değiştirildi.",
    };
    throw new ApiError(
      response.status, error?.code ?? "",
      (error && messages[error.code]) || error?.message || "Sunucudan geçerli yanıt alınamadı.",
      error?.details ?? [], result?.meta?.request_id,
    );
  }
  return result;
}

export function queryString(values: Record<string, string | number>) {
  return "?" + new URLSearchParams(
    Object.entries(values).filter(([, value]) => value !== "").map(([key, value]) => [key, String(value)]),
  );
}
