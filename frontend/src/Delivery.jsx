import { useState } from "react";

import { markAsSent, retryTicket } from "./api.js";

const time = (value) =>
  new Date(value).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });

/** What happened to the approved reply, and what a person can do if something broke. */
export default function Delivery({ ticket, error, onChanged }) {
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const { delivery } = ticket;
  const unsure = delivery?.status === "unsure";

  async function run(action) {
    setBusy(true);
    setProblem("");
    try {
      onChanged(await action(ticket.id));
    } catch (failure) {
      setProblem(failure.message);
    }
    setBusy(false);
  }

  if (ticket.status === "sent") {
    return delivery && <p className="hint">Sent {time(delivery.sent_at)}</p>;
  }
  if (ticket.status === "approved" && delivery?.error) {
    return (
      <section className="notice">
        <h2>Not sent yet</h2>
        <p>{delivery.error}</p>
        <p className="hint">The next attempt is {time(delivery.next_attempt_at)}.</p>
      </section>
    );
  }
  if (ticket.status !== "failed") return null;
  return (
    <section className="notice">
      <h2>{unsure ? "Was this email sent?" : delivery ? "The email was not sent" : "Something broke"}</h2>
      <p>{delivery?.error ?? error ?? "Unknown error"}</p>
      {unsure && <p>Look into the Sent folder of your mailbox before you choose.</p>}
      <div className="actions">
        {unsure && (
          <button disabled={busy} onClick={() => run(markAsSent)}>
            It was sent
          </button>
        )}
        <button disabled={busy} onClick={() => run(retryTicket)}>
          {unsure ? "It was not sent, send it again" : "Try again"}
        </button>
      </div>
      {problem && (
        <p className="error" role="alert">
          {problem}
        </p>
      )}
    </section>
  );
}
