import Link from "next/link";
import { api, bizQuery, type Call, type Stats } from "@/lib/api";
import { fmtDuration, fmtMoney, OUTCOMES } from "@/lib/format";
import { CallsChart } from "@/components/CallsChart";
import { CallsTable } from "@/components/CallsTable";

export default async function Overview({ searchParams }: { searchParams: Promise<{ days?: string }> }) {
  const { days = "30" } = await searchParams;
  const q = await bizQuery("&");
  const [stats, calls] = await Promise.all([
    api<Stats>(`/api/stats?days=${encodeURIComponent(days)}${q}`),
    api<{ items: Call[] }>(`/api/calls?limit=8${q}`),
  ]);
  const tz = stats.business.timezone;
  const tiles = [
    { label: "Calls handled", value: stats.total_calls.toString(), sub: `${stats.after_hours_calls} after hours` },
    { label: "Appointments booked", value: stats.booked.toString(), sub: `${Math.round(stats.booking_rate * 100)}% of calls` },
    { label: "Est. revenue booked", value: fmtMoney(stats.estimated_revenue), sub: "booked × avg visit value" },
    { label: "Minutes on the phone", value: stats.total_minutes.toString(), sub: `avg ${fmtDuration(stats.avg_duration_sec)}` },
    { label: "Upcoming appointments", value: stats.upcoming_appointments.toString(), sub: "", href: "/appointments" },
    { label: "Open messages", value: stats.open_messages.toString(), sub: "", href: "/messages" },
  ];

  return (
    <>
      <div className="page-head">
        <h1>{stats.business.name}</h1>
        <div className="seg">
          {["7", "30", "90"].map((d) => (
            <Link key={d} href={`/?days=${d}`} className={d === days ? "active" : ""}>
              {d} days
            </Link>
          ))}
        </div>
      </div>

      <section className="tiles">
        {tiles.map((t) => {
          const inner = (
            <>
              <div className="tile-label">{t.label}</div>
              <div className="tile-value">{t.value}</div>
              {t.sub && <div className="tile-sub">{t.sub}</div>}
            </>
          );
          return t.href ? (
            <Link key={t.label} href={t.href} className="tile tile-link">
              {inner}
            </Link>
          ) : (
            <div key={t.label} className="tile">
              {inner}
            </div>
          );
        })}
      </section>

      <section className="grid-2">
        <div className="card">
          <h2>Calls per day</h2>
          <CallsChart data={stats.calls_per_day} />
        </div>
        <div className="card">
          <h2>Outcomes</h2>
          <table className="table">
            <tbody>
              {Object.entries(stats.by_outcome)
                .sort((a, b) => b[1] - a[1])
                .map(([k, v]) => (
                  <tr key={k}>
                    <td>
                      <Link href={`/calls?outcome=${k}`}>{OUTCOMES[k] || k}</Link>
                    </td>
                    <td className="num">{v}</td>
                    <td className="num muted">{stats.total_calls ? Math.round((v / stats.total_calls) * 100) : 0}%</td>
                  </tr>
                ))}
              {stats.total_calls === 0 && (
                <tr>
                  <td className="muted">No calls yet. Call your number to test.</td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </section>

      <section className="card">
        <div className="card-head">
          <h2>Recent calls</h2>
          <Link href="/calls">View all →</Link>
        </div>
        <CallsTable calls={calls.items} tz={tz} />
      </section>
    </>
  );
}
