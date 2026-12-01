import { useState } from "react";
import type { Campaign } from "./model";

export default function Charts({
  campaigns,
  hourly = [],
}: {
  campaigns: Campaign[];
  hourly?: { hour: number; sent: number; replies: number }[];
}) {
  const [mode, setMode] = useState<"Volume" | "Replies">("Volume");
  const [active, setActive] = useState<number | null>(null);
  const total = campaigns.reduce((n, c) => n + c.accepted, 0);
  const confirmed = campaigns.reduce((n, c) => n + c.confirmed, 0);
  const bounced = campaigns.reduce((n, c) => n + c.bounced, 0);
  const unknown = Math.max(0, total - confirmed - bounced);
  const values = Array.from({ length: 24 }, (_, i) => {
    const h = hourly.find((h) => h.hour === i);
    return mode === "Volume" ? h?.sent || 0 : h?.replies || 0;
  });
  const max = Math.max(...values, 1);
  return (
    <div className="analytics-grid">
      <section className="panel pace-chart">
        <div className="section-heading">
          <div>
            <h2>Sending activity</h2>
            <p>Today’s hourly {mode.toLowerCase()} · UTC</p>
          </div>
          <div className="chart-toggle">
            {(["Volume", "Replies"] as const).map((m) => (
              <button
                key={m}
                aria-pressed={mode === m}
                onClick={() => {
                  setMode(m);
                  setActive(null);
                }}
              >
                {m}
              </button>
            ))}
          </div>
        </div>
        <div className="chart-readout" aria-live="polite">
          {active === null
            ? "Select a bar to inspect an hour"
            : `${String(active).padStart(2, "0")}:00 · ${values[active]} ${mode === "Volume" ? "emails" : "replies"}`}
        </div>
        <div className="bar-plot" aria-label="Hourly activity">
          {values.map((v, i) => (
            <button
              key={i}
              aria-label={`${i}:00, ${v} ${mode.toLowerCase()}`}
              className={active === i ? "selected" : ""}
              onClick={() => setActive(i)}
              style={{ height: `${Math.max(2, (v / max) * 100)}%` }}
            >
              <span>{v}</span>
            </button>
          ))}
        </div>
        <div className="axis">
          <span>00:00</span>
          <span>06:00</span>
          <span>12:00</span>
          <span>18:00</span>
          <span>23:00</span>
        </div>
        <small>Today’s recorded events. Zero means no events recorded.</small>
      </section>
      <section className="panel">
        <h2>Delivery outcomes</h2>
        <p>Recorded campaign totals</p>
        <div
          className="donut"
          role="img"
          aria-label={`${confirmed} confirmed, ${unknown} unconfirmed, ${bounced} bounced`}
          style={{
            background: total
              ? `conic-gradient(#71c6aa 0 ${(confirmed / total) * 100}%,#697894 ${(confirmed / total) * 100}% ${((confirmed + unknown) / total) * 100}%,#f17b8e ${((confirmed + unknown) / total) * 100}% 100%)`
              : "#30323d",
          }}
        >
          <div>
            <strong>{total}</strong>
            <small>accepted</small>
          </div>
        </div>
        <div className="chart-legend">
          {[
            ["Confirmed", confirmed, "#71c6aa"],
            ["Unconfirmed", unknown, "#697894"],
            ["Bounced", bounced, "#f17b8e"],
          ].map(([label, value, color]) => (
            <div key={label}>
              <i style={{ background: String(color) }} />
              <span>{label}</span>
              <strong>{value}</strong>
            </div>
          ))}
        </div>
      </section>
    </div>
  );
}
