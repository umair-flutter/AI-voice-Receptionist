import { api, currentBusinessId, type Business } from "@/lib/api";

type Check = { key: string; label: string; status: "ok" | "warn" | "fail"; detail: string; fix: string };
type Report = { live: boolean; checks: Check[]; summary: { ok: number; warn: number; fail: number } };

const BADGE: Record<Check["status"], { cls: string; text: string }> = {
  ok: { cls: "badge-booked", text: "Ready" },
  warn: { cls: "badge-cancelled", text: "Optional / check" },
  fail: { cls: "badge-urgent", text: "Missing" },
};

export default async function SetupPage() {
  const businesses = await api<Business[]>("/api/businesses");
  const id = (await currentBusinessId()) || businesses[0]?.id;
  if (!id) return <p>No business configured.</p>;
  const b = businesses.find((x) => x.id === id) || businesses[0];
  const r = await api<Report>(`/api/businesses/${encodeURIComponent(id)}/setup-status`);
  const order = { fail: 0, warn: 1, ok: 2 };
  const checks = [...r.checks].sort((a, c) => order[a.status] - order[c.status]);

  return (
    <>
      <div className="page-head">
        <h1>Go-live setup · {b.name}</h1>
      </div>

      {r.live ? (
        <div className="alert ok">
          Live: call <strong>{b.phone_number}</strong> and the AI receptionist answers.
        </div>
      ) : (
        <div className="alert">
          Not live yet: {r.summary.fail} required item{r.summary.fail === 1 ? "" : "s"} missing. Fix the red items below.
        </div>
      )}

      <section className="card">
        <h2>Checklist</h2>
        <table className="table">
          <tbody>
            {checks.map((c) => (
              <tr key={c.key}>
                <td className="nowrap">
                  <strong>{c.label}</strong>
                </td>
                <td className="nowrap">
                  <span className={`badge ${BADGE[c.status].cls}`}>{BADGE[c.status].text}</span>
                </td>
                <td>
                  {c.detail}
                  {c.fix && c.status !== "ok" && <div className="small muted">How to fix: {c.fix}</div>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      <section className="card">
        <h2>Go live from this computer</h2>
        <p className="small muted">
          Run in a terminal, in the <code>backend</code> folder. It starts a free public tunnel, adds security secrets,
          starts the backend and connects your number. Run it again after every restart (the tunnel address changes).
        </p>
        <code className="copy">python -m scripts.go_live --port 8000 --number +1XXXXXXXXXX</code>
        <p className="small muted">
          No Twilio number? Use a free Vapi number instead (US only, no SMS):{" "}
          <code>python -m scripts.go_live --provider vapi</code>. After the first time, just{" "}
          <code>python -m scripts.go_live</code>.
        </p>
      </section>
    </>
  );
}
