import { useCallback, useEffect, useState } from "react";

import { loadMe, loadTickets, signOut } from "./api.js";
import { STATUS } from "./labels.js";
import TicketView from "./TicketView.jsx";

const TABS = [
  { label: "To review", status: "needs_review", empty: "No drafts are waiting. New ones appear here." },
  { label: "Needs a person", status: "needs_human", empty: "No tickets need a person." },
  { label: "Approved", status: "approved", empty: "Nothing approved yet." },
  { label: "All", status: "", empty: "No tickets yet." },
];
const REFRESH_MS = 5000;

export default function Inbox() {
  const [me, setMe] = useState(null);
  const [tab, setTab] = useState(TABS[0]);
  const [tickets, setTickets] = useState(null); // null until the first answer arrives
  const [selectedId, setSelectedId] = useState(null);
  const [error, setError] = useState("");

  const refresh = useCallback(
    () =>
      loadTickets(tab.status).then(
        (loaded) => ({ loaded }),
        (problem) => ({ problem }),
      ),
    [tab],
  );

  useEffect(() => {
    loadMe().then(setMe, () => {});
  }, []);

  useEffect(() => {
    // "current" turns false when the tab changes, so a late answer can't fill the wrong list.
    let current = true;
    const update = async () => {
      const { loaded, problem } = await refresh();
      if (!current) return;
      if (loaded) setTickets(loaded);
      setError(problem?.message ?? "");
    };
    update();
    const timer = setInterval(update, REFRESH_MS);
    return () => {
      current = false;
      clearInterval(timer);
    };
  }, [refresh]);

  function openTab(next) {
    if (next === tab) return;
    setTab(next);
    setTickets(null);
    setSelectedId(null);
  }

  // The decided ticket stays open to show the result, but leaves the list at once.
  function decided(ticket) {
    setTickets((shown) =>
      shown?.filter((other) => other.id !== ticket.id || !tab.status || tab.status === ticket.status),
    );
  }

  return (
    <div className={selectedId ? "app reading" : "app"}>
      <header>
        <strong>HyperDesk</strong>
        <span className="who">{me && `${me.workspace_name} · ${me.email}`}</span>
        <button onClick={signOut}>Sign out</button>
      </header>

      <nav aria-label="Tickets">
        <div className="tabs">
          {TABS.map((each) => (
            <button key={each.label} aria-pressed={each === tab} onClick={() => openTab(each)}>
              {each.label}
            </button>
          ))}
        </div>
        {error && (
          <p className="error" role="alert">
            {error}
          </p>
        )}
        {!tickets && !error && <p className="hint">Loading…</p>}
        {tickets?.length === 0 && <p className="hint">{tab.empty}</p>}
        <ul>
          {tickets?.map((ticket) => (
            <li key={ticket.id}>
              <button
                aria-current={ticket.id === selectedId}
                onClick={() => setSelectedId(ticket.id)}
              >
                <span className="subject">{ticket.subject || "(no subject)"}</span>
                <span className="from">{ticket.customer_email}</span>
                <span className="meta">
                  {!tab.status && <span>{STATUS[ticket.status]}</span>}
                  {ticket.category && <span>{ticket.category}</span>}
                  {ticket.priority === "high" && <span className="high">High priority</span>}
                  <time dateTime={ticket.created_at}>
                    {new Date(ticket.created_at).toLocaleString([], {
                      dateStyle: "medium",
                      timeStyle: "short",
                    })}
                  </time>
                </span>
              </button>
            </li>
          ))}
        </ul>
      </nav>

      <main>
        {selectedId ? (
          // The key gives every ticket a fresh view, so one ticket's edits never show in another.
          <TicketView
            key={selectedId}
            id={selectedId}
            onBack={() => setSelectedId(null)}
            onDecided={decided}
          />
        ) : (
          <p className="hint">Choose a ticket to read it.</p>
        )}
      </main>
    </div>
  );
}
