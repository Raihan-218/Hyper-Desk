import { useCallback, useEffect, useState } from "react";

import { isDemo, loadMe, loadTickets, signOut } from "./api.js";
import { Tips } from "./Demo.jsx";
import { STATUS } from "./labels.js";
import TicketView from "./TicketView.jsx";
import Usage from "./Usage.jsx";

const TABS = [
  { label: "To review", statuses: ["needs_review"], empty: "No drafts are waiting. New ones appear here." },
  { label: "Needs a person", statuses: ["needs_human", "failed"], empty: "No tickets need a person." },
  { label: "Approved", statuses: ["approved", "sent"], empty: "Nothing approved yet." },
  { label: "All", statuses: [], empty: "No tickets yet." },
];
const REFRESH_MS = 5000;

const belongsIn = (tab, ticket) =>
  tab.statuses.length === 0 || tab.statuses.includes(ticket.status);

export default function Inbox() {
  const [me, setMe] = useState(null);
  const [tab, setTab] = useState(TABS[0]);
  const [tickets, setTickets] = useState(null); // null until the first answer arrives
  const [selectedId, setSelectedId] = useState(null);
  const [showUsage, setShowUsage] = useState(false);
  const [error, setError] = useState("");

  const refresh = useCallback(
    () =>
      loadTickets(tab.statuses).then(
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
      if (document.hidden) return; // a forgotten tab shouldn't keep the server busy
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
    setShowUsage(false);
    if (next === tab) return;
    setTab(next);
    setTickets(null);
    setSelectedId(null);
  }

  function openTicket(id) {
    setShowUsage(false);
    setSelectedId(id);
  }

  // The decided ticket stays open to show the result, but leaves the list at once.
  function decided(ticket) {
    setTickets((shown) =>
      shown?.filter((other) => other.id !== ticket.id || belongsIn(tab, ticket)),
    );
  }

  return (
    <div className={selectedId || showUsage ? "app reading" : "app"}>
      <header>
        <strong>HyperDesk</strong>
        {isDemo ? (
          <span className="note">Demo with invented emails. Nothing is really sent.</span>
        ) : (
          <span className="who">{me && `${me.workspace_name} · ${me.email}`}</span>
        )}
        <button aria-pressed={showUsage} onClick={() => setShowUsage(!showUsage)}>
          Usage
        </button>
        <button onClick={signOut}>{isDemo ? "Leave the demo" : "Sign out"}</button>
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
                aria-current={ticket.id === selectedId && !showUsage}
                onClick={() => openTicket(ticket.id)}
              >
                <span className="subject">{ticket.subject || "(no subject)"}</span>
                <span className="from">{ticket.customer_email}</span>
                <span className="meta">
                  {tab.statuses.length !== 1 && <span>{STATUS[ticket.status]}</span>}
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
        {showUsage ? (
          <Usage onBack={() => setShowUsage(false)} />
        ) : selectedId ? (
          // The key gives every ticket a fresh view, so one ticket's edits never show in another.
          <TicketView
            key={selectedId}
            id={selectedId}
            onBack={() => setSelectedId(null)}
            onDecided={decided}
          />
        ) : (
          <>
            <p className="hint">Choose a ticket to read it.</p>
            {isDemo && <Tips />}
          </>
        )}
      </main>
    </div>
  );
}
