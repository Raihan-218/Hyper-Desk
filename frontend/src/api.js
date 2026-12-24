// The only file that talks to the backend.

// Both are set when the public demo is built. Its API has its own address. Everywhere else, the
// web server passes /api on to FastAPI.
const API = import.meta.env.VITE_API_URL ?? "/api";
export const isDemo = import.meta.env.VITE_DEMO === "true";

// sessionStorage is emptied when the tab closes. A script injected into the page could read the
// token, so the app must never show an email or a document as HTML.
const KEY = "hyperdesk-token";

let onSignedOut = () => {};

export const isSignedIn = () => sessionStorage.getItem(KEY) !== null;

export function whenSignedOut(callback) {
  onSignedOut = callback;
}

export function signOut() {
  sessionStorage.removeItem(KEY);
  onSignedOut();
}

async function request(path, body) {
  const token = sessionStorage.getItem(KEY);
  let response;
  try {
    response = await fetch(`${API}${path}`, {
      method: body ? "POST" : "GET",
      headers: {
        ...(token && { Authorization: `Bearer ${token}` }),
        ...(body && { "Content-Type": "application/json" }),
      },
      body: body && JSON.stringify(body),
    });
  } catch {
    throw new Error("Can't reach the server. Is it running?");
  }
  // An error page from something in between isn't JSON.
  const data = await response.json().catch(() => null);
  if (response.ok) return data;
  if (response.status === 401 && token) signOut();
  // FastAPI sends text for our own errors and a list for invalid input.
  const detail = data?.detail;
  const message = Array.isArray(detail) ? detail[0]?.msg : detail;
  throw new Error(message ?? `The server answered with error ${response.status}.`);
}

export async function signIn(email, password) {
  const { access_token } = await request("/auth/login", { email, password });
  sessionStorage.setItem(KEY, access_token);
}

/** Ask the server if it is awake. A sleeping one starts when it gets a request. */
export async function checkServer() {
  try {
    const response = await fetch(`${API}/health`, { signal: AbortSignal.timeout(20_000) });
    // The hosting provider can answer with a page of its own while the server starts.
    return (await response.json()).status === "ok";
  } catch {
    return false;
  }
}

export async function openDemo() {
  const giveUp = Date.now() + 180_000;
  while (!(await checkServer())) {
    if (Date.now() > giveUp) throw new Error("The server didn't wake up. Please try again later.");
    await new Promise((resolve) => setTimeout(resolve, 3000));
  }
  const { access_token } = await request("/demo", {});
  sessionStorage.setItem(KEY, access_token);
}

export const loadMe = () => request("/auth/me");
export const loadUsage = () => request("/usage");
export const loadTickets = (statuses) =>
  request(`/tickets?limit=100${statuses.map((status) => `&status=${status}`).join("")}`);
export const loadTicket = (id) => request(`/tickets/${id}`);
export const retryTicket = (id) => request(`/tickets/${id}/retry`, {});
export const markAsSent = (id) => request(`/tickets/${id}/mark-sent`, {});
export const approveDraft = (id, body) => request(`/drafts/${id}/approve`, { body });
export const rejectDraft = (id, reason) => request(`/drafts/${id}/reject`, { reason });
