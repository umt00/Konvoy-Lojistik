import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { api, ApiError, type Schema } from "./client";

type Session = { access_token: string; expiresAt: number };
const storageKey = "konvoy.session";
const context = createContext<{
  session: Session | null;
  signIn: (data: Schema["LoginAuthenticated"]) => void;
  clearLocalSession: () => void;
  signOut: () => Promise<void>;
} | null>(null);

function storedSession(): Session | null {
  try {
    const value = JSON.parse(sessionStorage.getItem(storageKey) ?? "null");
    return typeof value?.access_token === "string" && value.expiresAt > Date.now() ? value : null;
  } catch {
    return null;
  }
}

export function SessionProvider({ children }: { children: ReactNode }) {
  const [session, setSession] = useState(storedSession);
  const cache = useQueryClient();

  useEffect(() => {
    if (session) sessionStorage.setItem(storageKey, JSON.stringify(session));
    else sessionStorage.removeItem(storageKey);
  }, [session]);

  useEffect(() => {
    if (!session) return;
    const token = session.access_token;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    let refreshing = false;
    function expire(event: Event) {
      if ((event as CustomEvent).detail === token) {
        cache.clear();
        setSession(null);
      }
    }
    async function refresh() {
      if (controller.signal.aborted || refreshing) return;
      clearTimeout(timer);
      const remaining = session!.expiresAt - Date.now();
      if (remaining <= 0) {
        cache.clear();
        setSession(null);
        return;
      }
      if (remaining > 600_000) {
        timer = setTimeout(refresh, remaining - 600_000);
        return;
      }
      refreshing = true;
      try {
        const { data } = await api<Schema["LoginAuthenticated"]>("/auth/refresh", {
          method: "POST", token, signal: controller.signal,
        });
        if (!controller.signal.aborted) {
          setSession(current => current?.access_token === token
            ? { access_token: data.access_token, expiresAt: Date.now() + data.expires_in * 1000 }
            : current);
        }
      } catch {
        if (!controller.signal.aborted) timer = setTimeout(refresh, 30_000);
      } finally {
        refreshing = false;
      }
    }
    window.addEventListener("konvoy:unauthorized", expire);
    window.addEventListener("focus", refresh);
    void refresh();
    return () => {
      controller.abort();
      clearTimeout(timer);
      window.removeEventListener("focus", refresh);
      window.removeEventListener("konvoy:unauthorized", expire);
    };
  }, [session, cache]);

  function clearLocalSession() {
    cache.clear();
    setSession(null);
  }

  return <context.Provider value={{
    session,
    signIn(data) {
      cache.clear();
      setSession({ access_token: data.access_token, expiresAt: Date.now() + data.expires_in * 1000 });
    },
    clearLocalSession,
    async signOut() {
      if (!session) return;
      try {
        await api("/auth/logout", { method: "POST", token: session.access_token });
      } catch (error) {
        if (!(error instanceof ApiError && error.status === 401)) throw error;
      }
      clearLocalSession();
    },
  }}>{children}</context.Provider>;
}

export function useSession() {
  const value = useContext(context);
  if (!value) throw new Error("SessionProvider missing");
  return value;
}
