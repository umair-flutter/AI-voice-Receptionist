import Link from "next/link";
import type { Call } from "@/lib/api";
import { fmtDateTime, fmtDuration } from "@/lib/format";
import { OutcomeBadge } from "./OutcomeBadge";

export function CallsTable({ calls, tz }: { calls: Call[]; tz: string }) {
  if (!calls.length) return <p className="muted">No calls yet.</p>;
  return (
    <table className="table">
      <thead>
        <tr>
          <th>When</th>
          <th>Caller</th>
          <th>Outcome</th>
          <th>Summary</th>
          <th className="num">Duration</th>
        </tr>
      </thead>
      <tbody>
        {calls.map((c) => (
          <tr key={c.id}>
            <td className="nowrap">
              <Link href={`/calls/${encodeURIComponent(c.id)}`}>{fmtDateTime(c.started_at || c.created_at, tz)}</Link>
              {c.after_hours && <span className="pill">after hours</span>}
              {c.direction === "outbound" && <span className="pill">outbound</span>}
            </td>
            <td>
              <div>{c.customer_name || "Unknown"}</div>
              <div className="muted small">{c.customer_phone}</div>
            </td>
            <td>
              <OutcomeBadge outcome={c.outcome} />
            </td>
            <td className="summary-cell">{c.summary || <span className="muted">—</span>}</td>
            <td className="num">{fmtDuration(c.duration_seconds)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
