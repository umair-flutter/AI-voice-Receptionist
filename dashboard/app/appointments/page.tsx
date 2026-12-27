import Link from "next/link";
import { api, bizQuery, type Appointment, type Stats } from "@/lib/api";
import { fmtDateTime } from "@/lib/format";
import { cancelAppointment, markAppointment } from "../actions";

export default async function AppointmentsPage({ searchParams }: { searchParams: Promise<{ view?: string }> }) {
  const { view = "upcoming" } = await searchParams;
  const biz = await bizQuery("&");
  const qs = view === "upcoming" ? "upcoming=true&status=booked" : "upcoming=false";
  const [appts, stats] = await Promise.all([
    api<Appointment[]>(`/api/appointments?${qs}${biz}`),
    api<Stats>(`/api/stats?days=1${biz}`),
  ]);
  const tz = stats.business.timezone;

  return (
    <>
      <div className="page-head">
        <h1>Appointments</h1>
        <div className="seg">
          <Link href="/appointments" className={view === "upcoming" ? "active" : ""}>Upcoming</Link>
          <Link href="/appointments?view=all" className={view === "all" ? "active" : ""}>All</Link>
        </div>
      </div>
      <section className="card">
        {!appts.length ? (
          <p className="muted">No appointments.</p>
        ) : (
          <table className="table">
            <thead>
              <tr>
                <th>When ({tz})</th>
                <th>Patient / customer</th>
                <th>Service / reason</th>
                <th>Status</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {appts.map((a) => (
                <tr key={a.id}>
                  <td className="nowrap">{fmtDateTime(a.start_time, tz)}</td>
                  <td>
                    <div>{a.name}</div>
                    <div className="muted small">{a.phone}</div>
                  </td>
                  <td>{a.service || a.reason || "—"}</td>
                  <td>
                    <span className={`badge badge-${a.status}`}>{a.status.replace("_", " ")}</span>
                    {a.status === "booked" && a.confirmed && <span className="pill">confirmed</span>}
                    {a.call_id && (
                      <Link className="small" href={`/calls/${encodeURIComponent(a.call_id)}`}> call</Link>
                    )}
                  </td>
                  <td className="actions">
                    {a.status === "booked" && (
                      <>
                        <form action={markAppointment}>
                          <input type="hidden" name="id" value={a.id} />
                          <input type="hidden" name="status" value="completed" />
                          <button className="btn btn-sm">Done</button>
                        </form>
                        <form action={markAppointment}>
                          <input type="hidden" name="id" value={a.id} />
                          <input type="hidden" name="status" value="no_show" />
                          <button className="btn btn-sm">No-show</button>
                        </form>
                        <form action={cancelAppointment}>
                          <input type="hidden" name="id" value={a.id} />
                          <button className="btn btn-sm btn-danger">Cancel</button>
                        </form>
                      </>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>
    </>
  );
}
