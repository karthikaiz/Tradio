"use client";

import { useCallback, useEffect, useState } from "react";
import { useSession } from "./auth";
import { api } from "./api";

/** Fetch an authenticated endpoint now and every `everyMs`; keeps the last good data when a refresh fails. */
export function useApi<T>(path: string, everyMs = 0) {
  const token = useSession()?.access_token;
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState("");
  const load = useCallback(async () => {
    if (!token) return;
    try { setData(await api<T>(path, token)); setError(""); }
    catch (e) { setError((e as Error).message); }
  }, [path, token]);
  useEffect(() => {
    const first = setTimeout(load, 0);
    const id = everyMs ? setInterval(load, everyMs) : undefined;
    return () => { clearTimeout(first); clearInterval(id); };
  }, [load, everyMs]);
  return { data, error, reload: load, token };
}
