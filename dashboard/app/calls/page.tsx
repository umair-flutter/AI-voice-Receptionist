import Link from "next/link";
import { api, bizQuery, type Call, type Stats } from "@/lib/api";
import { OUTCOMES } from "@/lib/format";
import { CallsTable } from "@/components/CallsTable";

const PAGE = 25;

export default async function CallsPage({
  searchParams,
}: {
  searchParams: Promise<{ outcome?: string; q?: string; page?: string }>;
}) {
  const { outcome = "", q = "", page = "1" } = await searchParams;
  const p = Math.max(1, parseInt(page, 10) || 1);
  const biz = await bizQuery("&");
  const params = new URLSearchParams({ limit: String(PAGE), offset: String((p - 1) * PAGE) });
  if (outcome) params.set("outcome", outcome);
  if (q) params.set("q", q);
  const [data, stats] = await Promise.all([
    api<{ total: number; items: Call[] }>(`/api/calls?${params}${biz}`),
    api<Stats>(`/api/stats?days=1${biz}`),
  ]);
  const pages = Math.max(1, Math.ceil(data.total / PAGE));
  const link = (n: number) => `/calls?${new URLSearchParams({ ...(outcome && { outcome }), ...(q && { q }), page: String(n) })}`;

  return (
    <>
      <div className="page-head">
        <h1>Calls</h1>
        <a className="btn" href={`/api/export${biz ? "?" + biz.slice(1) : ""}`}>
          Export CSV
        </a>
      </div>
      <form className="filters">
        <input name="q" placeholder="Search name, phone, summary, transcript…" defaultValue={q} />
        <select name="outcome" defaultValue={outcome}>
          <option value="">All outcomes</option>
          {Object.entries(OUTCOMES).map(([k, v]) => (
            <option key={k} value={k}>
              {v}
            </option>
          ))}
        </select>
        <button className="btn">Filter</button>
      </form>
      <section className="card">
        <p className="muted small">{data.total} calls</p>
        <CallsTable calls={data.items} tz={stats.business.timezone} />
        {pages > 1 && (
          <div className="pager">
            {p > 1 && <Link href={link(p - 1)}>← Prev</Link>}
            <span>
              Page {p} of {pages}
            </span>
            {p < pages && <Link href={link(p + 1)}>Next →</Link>}
          </div>
        )}
      </section>
    </>
  );
}
