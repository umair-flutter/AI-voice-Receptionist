import "./globals.css";
import Link from "next/link";
import type { Metadata } from "next";
import { api, currentBusinessId, type Business } from "@/lib/api";
import { selectBusiness } from "./actions";

export const metadata: Metadata = { title: "AI Receptionist Dashboard" };
export const dynamic = "force-dynamic";

export default async function RootLayout({ children }: { children: React.ReactNode }) {
  let businesses: Business[] = [];
  let backendDown = false;
  try {
    businesses = await api<Business[]>("/api/businesses");
  } catch {
    backendDown = true;
  }
  const current = (await currentBusinessId()) || businesses[0]?.id;

  return (
    <html lang="en">
      <body>
        <header className="topbar">
          <div className="brand">AI Receptionist</div>
          <nav>
            <Link href="/">Overview</Link>
            <Link href="/calls">Calls</Link>
            <Link href="/appointments">Appointments</Link>
            <Link href="/messages">Messages</Link>
            <Link href="/settings">Settings</Link>
            <Link href="/setup">Setup</Link>
          </nav>
          {businesses.length > 1 && (
            <form action={selectBusiness} className="switcher">
              <select name="business_id" defaultValue={current}>
                {businesses.map((b) => (
                  <option key={b.id} value={b.id}>
                    {b.name}
                  </option>
                ))}
              </select>
              <button className="btn btn-sm">Switch</button>
            </form>
          )}
        </header>
        <main className="container">
          {backendDown ? (
            <div className="alert">
              Cannot reach the backend. Check <code>BACKEND_URL</code> and <code>BACKEND_API_KEY</code> in{" "}
              <code>dashboard/.env.local</code>, and that the FastAPI server is running.
            </div>
          ) : (
            children
          )}
        </main>
      </body>
    </html>
  );
}
