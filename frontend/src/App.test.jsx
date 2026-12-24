import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import App from "./App.jsx";

const BODY = "Hello, you can send it back within 30 days.";

const summary = {
  id: "t1",
  customer_email: "priya@example.com",
  subject: "Return",
  category: "returns",
  priority: "normal",
  status: "needs_review",
  handoff_reason: null,
  created_at: "2026-12-24T10:00:00Z",
};
const draft = {
  id: "d1",
  body: BODY,
  edited_body: null,
  status: "pending",
  reviewer_email: null,
  citations: [{ chunk_id: "c1", heading: "Returns > Time limit", quote: "Within 30 days." }],
};

let server; // the answer for each "METHOD path"
let calls;

const delivery = {
  status: "sent",
  attempts: 1,
  next_attempt_at: "2026-12-24T10:05:00Z",
  error: null,
  sent_at: "2026-12-24T10:05:00Z",
};

const ticket = (changes = {}, draftChanges = {}) => ({
  ...summary,
  messages: [{ direction: "inbound", body: "How long do I have?", created_at: summary.created_at }],
  runs: [{ error: null, draft: { ...draft, ...draftChanges } }],
  delivery: null,
  ...changes,
});

beforeEach(() => {
  sessionStorage.clear();
  calls = [];
  server = {
    "POST /api/auth/login": [200, { access_token: "token" }],
    "GET /api/auth/me": [200, { email: "agent@example.com", workspace_name: "Acme" }],
    "GET /api/tickets": [200, [summary]],
    "GET /api/tickets/t1": [200, ticket()],
  };
  vi.stubGlobal("fetch", async (url, { method, body, headers }) => {
    const key = `${method} ${url.split("?")[0]}`;
    calls.push({ key, url, headers, body: body && JSON.parse(body) });
    const [status, data] = server[key] ?? [404, { detail: `No answer for ${key}` }];
    // Like the real server, it remembers a changed ticket.
    if (method === "POST" && data.messages) server["GET /api/tickets/t1"] = [200, data];
    return { ok: status < 400, status, json: async () => data };
  });
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

const sent = (key) => calls.filter((call) => call.key === key);
const click = (name) => userEvent.click(screen.getByRole("button", { name }));

async function openTicket() {
  sessionStorage.setItem("hyperdesk-token", "token");
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: /Return/ }));
  return screen.findByRole("heading", { level: 1, name: "Return" });
}

test("signing in opens the drafts that wait for a review", async () => {
  render(<App />);
  await userEvent.type(screen.getByLabelText("Email"), "agent@example.com");
  await userEvent.type(screen.getByLabelText("Password"), "a password");
  await click("Sign in");
  await screen.findByRole("button", { name: /Return/ });
  const [request] = sent("GET /api/tickets");
  expect(request.url).toContain("status=needs_review");
  expect(request.headers.Authorization).toBe("Bearer token");
});

test("a wrong password shows the server's message", async () => {
  server["POST /api/auth/login"] = [401, { detail: "Wrong email or password" }];
  render(<App />);
  await userEvent.type(screen.getByLabelText("Email"), "agent@example.com");
  await userEvent.type(screen.getByLabelText("Password"), "wrong");
  await click("Sign in");
  expect((await screen.findByRole("alert")).textContent).toBe("Wrong email or password");
});

test("an expired login brings the login page back", async () => {
  sessionStorage.setItem("hyperdesk-token", "old");
  server["GET /api/tickets"] = [401, { detail: "Not signed in" }];
  render(<App />);
  await screen.findByRole("button", { name: "Sign in" });
  expect(sessionStorage.length).toBe(0);
});

test("the draft is shown next to its source", async () => {
  await openTicket();
  expect(screen.getByLabelText("Reply").value).toBe(BODY);
  expect(screen.getByText("Returns > Time limit")).toBeTruthy();
  expect(screen.getByText("Within 30 days.")).toBeTruthy();
});

test("approving sends the text on the screen and takes the ticket off the list", async () => {
  server["POST /api/drafts/d1/approve"] = [
    200,
    ticket({ status: "approved" }, { status: "approved", reviewer_email: "agent@example.com" }),
  ];
  await openTicket();
  await click("Approve");
  await screen.findByText("Approved by agent@example.com");
  expect(sent("POST /api/drafts/d1/approve")[0].body).toEqual({ body: BODY });
  expect(within(screen.getByRole("navigation")).queryByText("Return")).toBeNull();
  expect(screen.queryByRole("button", { name: "Reject" })).toBeNull();
});

test("an edited reply is sent with the changes", async () => {
  server["POST /api/drafts/d1/approve"] = [200, ticket({ status: "approved" })];
  await openTicket();
  await userEvent.type(screen.getByLabelText("Reply"), " Bye!");
  await click("Approve with changes");
  expect(sent("POST /api/drafts/d1/approve")[0].body).toEqual({ body: `${BODY} Bye!` });
});

test("an empty reply can't be approved", async () => {
  await openTicket();
  await userEvent.clear(screen.getByLabelText("Reply"));
  expect(screen.getByRole("button", { name: /Approve with/ }).disabled).toBe(true);
});

test("rejecting needs a reason", async () => {
  const rejected = ticket(
    { status: "needs_human", handoff_reason: "The draft was rejected: Wrong product" },
    { status: "rejected" },
  );
  server["POST /api/drafts/d1/reject"] = [200, rejected];
  await openTicket();
  await click("Reject");
  expect(screen.getByRole("button", { name: "Reject draft" }).disabled).toBe(true);
  await userEvent.type(screen.getByLabelText(/What is wrong/), "Wrong product");
  await click("Reject draft");
  await screen.findByText("The draft was rejected: Wrong product");
  expect(sent("POST /api/drafts/d1/reject")[0].body).toEqual({ reason: "Wrong product" });
});

test("a failed approval keeps the edited text", async () => {
  server["POST /api/drafts/d1/approve"] = [
    409,
    { detail: "Someone already reviewed this draft" },
  ];
  await openTicket();
  await userEvent.type(screen.getByLabelText("Reply"), " Bye!");
  await click("Approve with changes");
  expect((await screen.findByRole("alert")).textContent).toBe(
    "Someone already reviewed this draft",
  );
  expect(screen.getByLabelText("Reply").value).toBe(`${BODY} Bye!`);
});

test("the automatic refresh doesn't undo an edit", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  await openTicket();
  const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
  await user.type(screen.getByLabelText("Reply"), " Bye!");
  const before = sent("GET /api/tickets").length;
  await vi.advanceTimersByTimeAsync(11_000);
  await waitFor(() => expect(sent("GET /api/tickets").length).toBeGreaterThan(before));
  expect(screen.getByLabelText("Reply").value).toBe(`${BODY} Bye!`);
});

test("an email with HTML is shown as plain text", async () => {
  const body = '<img src=x onerror="alert(1)"><b>hi</b>';
  server["GET /api/tickets/t1"] = [
    200,
    ticket({ messages: [{ direction: "inbound", body, created_at: summary.created_at }] }),
  ];
  await openTicket();
  expect(screen.getByLabelText("Customer's email").textContent).toBe(body);
  expect(document.querySelector("img")).toBeNull();
});

test("a sent reply shows when it was sent, and only once", async () => {
  server["GET /api/tickets/t1"] = [
    200,
    ticket(
      {
        status: "sent",
        delivery,
        messages: [...ticket().messages, { direction: "outbound", body: BODY, created_at: "x" }],
      },
      { status: "approved" },
    ),
  ];
  await openTicket();
  expect(screen.getByText(/^Sent .*2026/)).toBeTruthy();
  expect(screen.getAllByText(BODY)).toHaveLength(1);
});

test("a failed email can be tried again", async () => {
  const failed = { ...delivery, status: "failed", error: "No such user" };
  server["GET /api/tickets/t1"] = [
    200,
    ticket({ status: "failed", delivery: failed }, { status: "approved" }),
  ];
  server["POST /api/tickets/t1/retry"] = [
    200,
    ticket({ status: "approved", delivery: { ...delivery, status: "pending" } }, { status: "approved" }),
  ];
  await openTicket();
  expect(screen.getByText("No such user")).toBeTruthy();
  expect(screen.queryByRole("button", { name: "It was sent" })).toBeNull();
  await click("Try again");
  await screen.findByText("Approved, waiting to be sent");
  expect(sent("POST /api/tickets/t1/retry")).toHaveLength(1);
});

test("a doubtful email asks a person before anything is sent again", async () => {
  const unsure = { ...delivery, status: "unsure", error: "The connection broke while sending." };
  server["GET /api/tickets/t1"] = [
    200,
    ticket({ status: "failed", delivery: unsure }, { status: "approved" }),
  ];
  server["POST /api/tickets/t1/mark-sent"] = [
    200,
    ticket({ status: "sent", delivery }, { status: "approved" }),
  ];
  await openTicket();
  expect(screen.getByRole("heading", { name: "Was this email sent?" })).toBeTruthy();
  await click("It was sent");
  await screen.findByText(/^Sent .*2026/);
  expect(sent("POST /api/tickets/t1/retry")).toHaveLength(0);
});
