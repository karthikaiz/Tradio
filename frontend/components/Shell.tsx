"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect } from "react";
import { useSession } from "@/lib/auth";
import { supabase } from "@/lib/supabase";

const LINKS = [["/dashboard", "Watchlist"], ["/portfolio", "Portfolio"], ["/bot", "Bot"]];

/** Page frame: redirects to sign-in when signed out, otherwise nav + content. */
export default function Shell({ children }: { children: React.ReactNode }) {
  const session = useSession();
  const router = useRouter();
  useEffect(() => { if (session === null) router.replace("/"); }, [session, router]);
  if (!session) return null;
  return (
    <>
      <nav className="flex items-center gap-5 px-5 py-3 border-b" style={{ borderColor: "var(--border)" }}>
        <b className="font-mono tracking-widest" style={{ color: "var(--accent)" }}>TRADIO</b>
        {LINKS.map(([href, label]) => <Link key={href} href={href} className="muted hover:text-white">{label}</Link>)}
        <button className="muted ml-auto" onClick={() => supabase.auth.signOut()}>Sign out</button>
      </nav>
      <main className="mx-auto max-w-5xl p-5">{children}</main>
    </>
  );
}
