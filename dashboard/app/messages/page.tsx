import Link from "next/link";
import { api, bizQuery, type Message, type Stats } from "@/lib/api";
import { fmtDateTime } from "@/lib/format";
import { resolveMessage } from "../actions";

export default async function MessagesPage({ searchParams }: { searchParams: Promise<{ status?: string }> }) {
  const { status = "new" } = await searchParams;
  const biz = await bizQuery("&");
  const [msgs, stats] = await Promise.all([
    api<Message[]>(`/api/messages?${status === "all" ? "" : `status=${status}`}${biz}`),
    api<Stats>(`/api/stats?days=1${biz}`),
  ]);
  const tz = stats.business.timezone;
  return (
    <>
      <div className="page-head">
        <h1>Messages</h1>
        <div className="seg">
          <Link href="/messages" className={status === "new" ? "active" : ""}>Open</Link>
          <Link href="/messages?status=all" className={status === "all" ? "active" : ""}>All</Link>
        </div>
      </div>
      <section className="card">
        {!msgs.length && <p className="muted">Inbox zero. Nothing waiting.</p>}
        {msgs.map((m) => (
          <div key={m.id} className={`message ${m.urgent ? "urgent" : ""}`}>
            <div className="message-head">
              <div>
                {m.urgent && <span className="badge badge-urgent">Urgent</span>} <strong>{m.name}</strong>{" "}
                <a href={`tel:${m.phone}`}>{m.phone}</a>
                <span className="muted small"> · {fmtDateTime(m.created_at, tz)} · via {m.channel}</span>
                {m.call_id && (
                  <Link className="small" href={`/calls/${encodeURIComponent(m.call_id)}`}> · call</Link>
                )}
              </div>
              {m.status === "new" ? (
                <form action={resolveMessage}>
                  <input type="hidden" name="id" value={m.id} />
                  <button className="btn btn-sm">Mark resolved</button>
                </form>
              ) : (
                <span className="muted small">resolved</span>
              )}
            </div>
            <p>{m.message}</p>
          </div>
        ))}
      </section>
    </>
  );
}
