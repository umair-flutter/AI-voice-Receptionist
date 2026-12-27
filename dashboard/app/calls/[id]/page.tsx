import Link from "next/link";
import { notFound } from "next/navigation";
import { api, ApiError, type Appointment, type Business, type Call, type Message } from "@/lib/api";
import { fmtDateTime, fmtDuration } from "@/lib/format";
import { OutcomeBadge } from "@/components/OutcomeBadge";

type CallDetail = Call & { appointments: Appointment[]; messages_left: Message[] };

export default async function CallDetailPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  let call: CallDetail;
  try {
    call = await api<CallDetail>(`/api/calls/${encodeURIComponent(id)}`);
  } catch (e) {
    if (e instanceof ApiError && e.status === 404) notFound();
    throw e;
  }
  const biz = await api<Business>(`/api/businesses/${encodeURIComponent(call.business_id)}`);
  const tz = biz.timezone;
  const turns = (call.messages || []).filter((m) => ["user", "bot", "assistant"].includes(m.role));

  return (
    <>
      <p>
        <Link href="/calls">← All calls</Link>
      </p>
      <div className="page-head">
        <h1>
          {call.customer_name || "Unknown caller"} <span className="muted">{call.customer_phone}</span>
        </h1>
        <OutcomeBadge outcome={call.outcome} />
      </div>

      <section className="grid-2">
        <div className="card">
          <h2>Summary</h2>
          <p>{call.summary || <span className="muted">No summary (call may still be in progress).</span>}</p>
          <dl className="kv">
            <dt>Started</dt>
            <dd>{fmtDateTime(call.started_at, tz)}</dd>
            <dt>Duration</dt>
            <dd>{fmtDuration(call.duration_seconds)}</dd>
            <dt>Direction</dt>
            <dd>{call.direction}{call.after_hours ? " · after hours" : ""}</dd>
            <dt>Ended because</dt>
            <dd>{call.ended_reason || "—"}</dd>
            <dt>Sentiment</dt>
            <dd>{call.sentiment || "—"}</dd>
            <dt>Cost</dt>
            <dd>{call.cost != null ? `$${call.cost.toFixed(2)}` : "—"}</dd>
          </dl>
          {call.recording_url && (
            <>
              <h3>Recording</h3>
              <audio controls preload="none" src={call.recording_url} style={{ width: "100%" }} />
            </>
          )}
        </div>
        <div className="card">
          <h2>What happened</h2>
          {call.appointments.map((a) => (
            <div key={a.id} className="event">
              <strong>Appointment {a.status}</strong>: {fmtDateTime(a.start_time, tz)} · {a.service || a.reason}
            </div>
          ))}
          {call.messages_left.map((m) => (
            <div key={m.id} className="event">
              <strong>{m.urgent ? "Urgent message" : "Message"}</strong>: {m.message}
            </div>
          ))}
          {!call.appointments.length && !call.messages_left.length && <p className="muted">No bookings or messages on this call.</p>}
          {call.structured_data && (
            <>
              <h3>Extracted data</h3>
              <dl className="kv">
                {Object.entries(call.structured_data).map(([k, v]) => (
                  <div key={k} style={{ display: "contents" }}>
                    <dt>{k.replace(/_/g, " ")}</dt>
                    <dd>{String(v)}</dd>
                  </div>
                ))}
              </dl>
            </>
          )}
        </div>
      </section>

      <section className="card">
        <h2>Transcript</h2>
        {turns.length ? (
          <div className="transcript">
            {turns.map((m, i) => (
              <div key={i} className={`bubble ${m.role === "user" ? "user" : "bot"}`}>
                <div className="who">{m.role === "user" ? "Caller" : "AI receptionist"}</div>
                {m.message || m.content}
              </div>
            ))}
          </div>
        ) : call.transcript ? (
          <pre className="pre">{call.transcript}</pre>
        ) : (
          <p className="muted">No transcript yet.</p>
        )}
      </section>
    </>
  );
}
