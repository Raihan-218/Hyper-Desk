import { useEffect, useState } from "react";

import { loadUsage } from "./api.js";

const whole = (value) => value.toLocaleString();
const dollars = (value) =>
  value.toLocaleString([], { style: "currency", currency: "USD", maximumFractionDigits: 4 });
const seconds = (ms) => (ms === null ? "–" : `${(ms / 1000).toFixed(1)} s`);

const ROWS = [
  { label: "Emails the AI worked on", show: (period) => whole(period.runs) },
  { label: "Drafts approved without changes", show: (period) => whole(period.approved) },
  { label: "Drafts approved with changes", show: (period) => whole(period.edited) },
  { label: "Drafts rejected", show: (period) => whole(period.rejected) },
  { label: "Drafts to review", show: (period) => whole(period.waiting) },
  { label: "Given to a person", show: (period) => whole(period.handed_over) },
  { label: "Failed", show: (period) => whole(period.failed) },
  { label: "Time per email", show: (period) => seconds(period.ms) },
  { label: "Tokens", show: (period) => whole(period.tokens) },
  { label: "Cost", show: (period) => dollars(period.cost_usd) },
];

/** What the AI did, how good its drafts were and what it cost. */
export default function Usage({ onBack }) {
  const [usage, setUsage] = useState(null);
  const [error, setError] = useState("");

  useEffect(() => {
    loadUsage().then(setUsage, (problem) => setError(problem.message));
  }, []);

  return (
    <article className="usage">
      <button className="back" onClick={onBack}>
        Back to the list
      </button>
      <h1>Usage</h1>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      {!usage && !error && <p className="hint">Loading…</p>}
      {usage && (
        <>
          <table>
            <thead>
              <tr>
                <td />
                {usage.periods.map(({ days }) => (
                  <th key={days} scope="col">
                    {days === 1 ? "24 hours" : `${days} days`}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {ROWS.map(({ label, show }) => (
                <tr key={label}>
                  <th scope="row">{label}</th>
                  {usage.periods.map((period) => (
                    <td key={period.days}>{show(period)}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
          <p className="hint">
            An email counts again if the AI had to try it again. The time is the middle value, so one
            slow email doesn&apos;t change it.
          </p>
          <p>
            The limit is {whole(usage.daily_tokens)} tokens in 24 hours. When it is reached, new
            emails go to a person.
          </p>
        </>
      )}
    </article>
  );
}
