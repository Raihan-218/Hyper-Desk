import { useEffect, useState } from "react";

import { loadTicket } from "./api.js";
import DraftReview from "./DraftReview.jsx";
import { STATUS } from "./labels.js";

const REFRESH_MS = 3000;

export default function TicketView({ id, onBack, onDecided }) {
  const [ticket, setTicket] = useState(null);
  const [error, setError] = useState("");
  const waiting = !ticket || ticket.status === "new" || ticket.status === "processing";

  useEffect(() => {
    if (!waiting) return;
    let current = true;
    const update = () =>
      loadTicket(id).then(
        (loaded) => {
          if (!current) return;
          setTicket(loaded);
          setError("");
        },
        (problem) => current && setError(problem.message),
      );
    update();
    const timer = setInterval(update, REFRESH_MS);
    return () => {
      current = false;
      clearInterval(timer);
    };
  }, [id, waiting]);

  function changed(updated) {
    setTicket(updated);
    onDecided(updated);
  }

  const run = ticket?.runs.at(-1);
  return (
    <article>
      <button className="back" onClick={onBack}>
        Back to the list
      </button>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      {!ticket && !error && <p className="hint">Loading…</p>}
      {ticket && (
        <>
          <h1>{ticket.subject || "(no subject)"}</h1>
          <p className="meta">
            <span>{ticket.customer_email}</span>
            <span className="status">{STATUS[ticket.status]}</span>
          </p>

          {ticket.messages.map((message) => (
            <section key={message.created_at} className="email" aria-label="Customer's email">
              {message.body || "(empty email)"}
            </section>
          ))}

          {ticket.handoff_reason && (
            <section className="notice">
              <h2>Why this needs a person</h2>
              <p>{ticket.handoff_reason}</p>
            </section>
          )}
          {ticket.status === "failed" && (
            <section className="notice">
              <h2>Something broke</h2>
              <p>{run?.error ?? "Unknown error"}</p>
            </section>
          )}
          {run?.draft && <DraftReview draft={run.draft} onChanged={changed} />}
        </>
      )}
    </article>
  );
}
