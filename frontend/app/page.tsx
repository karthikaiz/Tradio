"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { useSession } from "@/lib/auth";
import { supabase } from "@/lib/supabase";

export default function SignIn() {
  const session = useSession();
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");

  useEffect(() => { if (session) router.replace("/dashboard"); }, [session, router]);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    const { error } = await supabase.auth.signInWithPassword({ email, password });
    setError(error?.message ?? "");
  }

  if (session !== null) return null;
  return (
    <form onSubmit={submit} className="mx-auto mt-32 flex max-w-xs flex-col gap-3">
      <h1 className="text-center font-mono text-3xl font-black tracking-widest" style={{ color: "var(--accent)" }}>TRADIO</h1>
      <input className="input" type="email" required placeholder="Email" autoComplete="email" value={email} onChange={(e) => setEmail(e.target.value)} />
      <input className="input" type="password" required placeholder="Password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} />
      {error && <p className="down text-sm">{error}</p>}
      <button className="btn">Sign in</button>
    </form>
  );
}
