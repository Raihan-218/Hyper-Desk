import { useEffect, useState } from "react";

import { checkServer, openDemo } from "./api.js";
import reviewScreen from "./review-screen.png";

const CODE = "https://github.com/Raihan-218/Hyper-Desk";

/** The first page of the public demo. It takes the place of the login. */
export default function Demo({ onSignedIn }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  // The free server sleeps when nobody uses it. This wakes it up while the visitor still reads.
  useEffect(() => {
    checkServer();
  }, []);

  async function open() {
    setBusy(true);
    setError("");
    try {
      await openDemo();
      onSignedIn();
    } catch (problem) {
      setError(problem.message);
      setBusy(false);
    }
  }

  return (
    <main className="demo">
      <h1>HyperDesk</h1>
      <p className="lead">
        It reads support emails, finds the answer in a company&apos;s help docs and drafts a reply
        with its sources. A person approves every reply before it is sent.
      </p>
      <div className="actions">
        <button className="primary" disabled={busy} onClick={open}>
          {busy ? "Opening…" : "Open the demo"}
        </button>
        <a href={CODE}>See the code on GitHub</a>
      </div>
      <div role="status">
        {busy && (
          <>
            <progress aria-label="Opening the demo" />
            <p className="hint">
              If nobody was here for a while, the free server has to wake up first. That takes about
              a minute.
            </p>
          </>
        )}
      </div>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}

      <img
        src={reviewScreen}
        width="1800"
        height="900"
        alt="The review screen: a customer's email, the drafted reply and the help doc it is based on."
      />
      <Tips />

      <h2>What is real here</h2>
      <ul>
        <li>
          A small language model wrote every draft, mistakes included. It ran on a laptop
          beforehand, because it is too big for this free server. So you can&apos;t send in your own
          email here. <a href={`${CODE}#run-it-with-docker`}>Run it on your computer</a> to do that.
        </li>
        <li>
          The shop, its customers and their emails are invented. So are the three decisions that were
          made before you came.
        </li>
        <li>Your approvals and changes are saved like in the real app, but no email is sent.</li>
        <li>You get your own copy. Nobody else sees what you do, and it is deleted after a day.</li>
      </ul>
    </main>
  );
}

export function Tips() {
  return (
    <section>
      <h2>What to try</h2>
      <ol>
        <li>Compare a draft with its sources. Then approve it, change it or reject it.</li>
        <li>One draft promises money that the help docs don&apos;t promise. Can you find it?</li>
        <li>Under &quot;Needs a person&quot;, see why the AI didn&apos;t answer some emails.</li>
      </ol>
    </section>
  );
}
