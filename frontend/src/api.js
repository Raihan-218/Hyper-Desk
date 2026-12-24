// The only file that talks to the backend.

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
    response = await fetch(`/api${path}`, {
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

export const loadMe = () => request("/auth/me");
export const loadTickets = (statuses) =>
  request(`/tickets?limit=100${statuses.map((status) => `&status=${status}`).join("")}`);
export const loadTicket = (id) => request(`/tickets/${id}`);
export const retryTicket = (id) => request(`/tickets/${id}/retry`, {});
export const markAsSent = (id) => request(`/tickets/${id}/mark-sent`, {});
export const approveDraft = (id, body) => request(`/drafts/${id}/approve`, { body });
export const rejectDraft = (id, reason) => request(`/drafts/${id}/reject`, { reason });
