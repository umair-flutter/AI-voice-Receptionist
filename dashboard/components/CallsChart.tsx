/** Single-series bar chart: calls per day. One hue, rounded data-ends, 2px gaps, hover tooltip per bar,
 *  plus a visually-hidden table for screen readers. */
export function CallsChart({ data }: { data: { date: string; calls: number }[] }) {
  const max = Math.max(1, ...data.map((d) => d.calls));
  // Midpoint label only when it is a distinct whole number (avoids "1, 1, 0").
  const mid = max / 2;
  const ticks = [String(max), Number.isInteger(mid) ? String(mid) : "", "0"];
  return (
    <figure className="chart" aria-label="Calls per day">
      <div className="chart-body">
        <div className="chart-axis">
          {ticks.map((t, i) => (
            <span key={i}>{t}</span>
          ))}
        </div>
        <div className="chart-plot">
          {data.map((d) => (
            <div className="chart-col" key={d.date} tabIndex={0}>
              <div className="chart-bar" style={{ height: `${(d.calls / max) * 100}%` }} />
              <div className="chart-tip">
                <strong>{d.calls}</strong> call{d.calls === 1 ? "" : "s"}
                <br />
                {new Date(d.date + "T12:00:00").toLocaleDateString("en-US", { weekday: "short", month: "short", day: "numeric" })}
              </div>
            </div>
          ))}
        </div>
      </div>
      <div className="chart-x">
        <span>{data[0]?.date}</span>
        <span>{data[data.length - 1]?.date}</span>
      </div>
      <table className="sr-only">
        <caption>Calls per day</caption>
        <tbody>
          {data.map((d) => (
            <tr key={d.date}>
              <td>{d.date}</td>
              <td>{d.calls}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </figure>
  );
}
