import { useState } from "react";

import { approveDraft, rejectDraft } from "./api.js";

const DECIDED = { approved: "Approved", rejected: "Rejected" };

export default function DraftReview({ draft, onChanged }) {
  const [text, setText] = useState(draft.body);
  const [rejecting, setRejecting] = useState(false);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const edited = text.trim() !== draft.body;

  async function decide(send) {
    setBusy(true);
    setError("");
    try {
      onChanged(await send());
    } catch (problem) {
      setError(problem.message);
      setBusy(false);
    }
  }

  return (
    <div className="review">
      <section>
        <h2>{draft.status === "pending" ? <label htmlFor="reply">Reply</label> : "Reply"}</h2>
        {draft.status === "pending" ? (
          <>
            <textarea
              id="reply"
              rows="9"
              maxLength="10000"
              value={text}
              disabled={busy}
              onChange={(event) => setText(event.target.value)}
            />
            {rejecting ? (
              <form
                onSubmit={(event) => {
                  event.preventDefault();
                  decide(() => rejectDraft(draft.id, reason));
                }}
              >
                <label htmlFor="reason">What is wrong with this draft?</label>
                <input
                  id="reason"
                  value={reason}
                  maxLength="500"
                  autoFocus
                  onChange={(event) => setReason(event.target.value)}
                />
                <div className="actions">
                  <button className="danger" disabled={busy || !reason.trim()}>
                    Reject draft
                  </button>
                  <button type="button" disabled={busy} onClick={() => setRejecting(false)}>
                    Keep reviewing
                  </button>
                </div>
              </form>
            ) : (
              <div className="actions">
                <button
                  className="primary"
                  disabled={busy || !text.trim()}
                  onClick={() => decide(() => approveDraft(draft.id, text))}
                >
                  {edited ? "Approve with changes" : "Approve"}
                </button>
                <button disabled={busy} onClick={() => setRejecting(true)}>
                  Reject
                </button>
                {edited && (
                  <button disabled={busy} onClick={() => setText(draft.body)}>
                    Undo changes
                  </button>
                )}
              </div>
            )}
          </>
        ) : (
          <>
            <p className="reply">{draft.edited_body ?? draft.body}</p>
            <p className="hint">
              {DECIDED[draft.status]}
              {draft.edited_body && " with changes"}
              {draft.reviewer_email && ` by ${draft.reviewer_email}`}
            </p>
            {draft.edited_body && (
              <details>
                <summary>Show the AI's version</summary>
                <p className="reply">{draft.body}</p>
              </details>
            )}
          </>
        )}
        {error && (
          <p className="error" role="alert">
            {error}
          </p>
        )}
      </section>

      <section>
        <h2>Sources</h2>
        {draft.status === "pending" && (
          <p className="hint">Check that the reply says the same as these help docs.</p>
        )}
        {draft.citations.map((citation) => (
          <figure key={citation.heading + citation.quote}>
            <figcaption>{citation.heading}</figcaption>
            <blockquote>{citation.quote}</blockquote>
            {!citation.chunk_id && (
              <p className="error">This help doc was deleted after the draft was written.</p>
            )}
          </figure>
        ))}
      </section>
    </div>
  );
}
