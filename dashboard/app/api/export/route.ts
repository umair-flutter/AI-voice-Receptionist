import { NextRequest } from "next/server";
import { apiKey, backendUrl } from "@/lib/api";

/** Proxies the CSV export so the backend API key never reaches the browser. */
export async function GET(req: NextRequest) {
  const id = req.nextUrl.searchParams.get("business_id");
  const res = await fetch(backendUrl(`/api/calls.csv${id ? `?business_id=${encodeURIComponent(id)}` : ""}`), {
    headers: { "X-API-Key": apiKey() },
    cache: "no-store",
  });
  return new Response(res.body, {
    status: res.status,
    headers: {
      "Content-Type": "text/csv",
      "Content-Disposition": res.headers.get("Content-Disposition") || 'attachment; filename="calls.csv"',
    },
  });
}
