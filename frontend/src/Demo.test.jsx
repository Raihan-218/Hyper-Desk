import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

// The app reads both when it is loaded, so they have to be set first.
vi.stubEnv("VITE_DEMO", "true");
vi.stubEnv("VITE_API_URL", "https://api.example.com");
const { default: App } = await import("./App.jsx");

const ticket = {
  id: "t1",
  customer_email: "priya@example.com",
  subject: "Return",
  status: "needs_review",
  created_at: "2026-12-24T10:00:00Z",
};
const json = (data, status = 200) => ({ ok: status < 400, status, json: async () => data });
const page = { ok: true, status: 200, json: () => Promise.reject(new SyntaxError("not JSON")) };

let health; // the server's answers while it wakes up. After that, it is awake.
let demo;
let calls;

beforeEach(() => {
  sessionStorage.clear();
  vi.useFakeTimers({ shouldAdvanceTime: true });
  health = [];
  demo = json({ access_token: "token" }, 201);
  calls = [];
  vi.stubGlobal("fetch", async (url, { method = "GET" }) => {
    calls.push(`${method} ${url}`);
    if (url.endsWith("/health")) {
      const answer = health.shift() ?? json({ status: "ok" });
      if (answer instanceof Error) throw answer;
      return answer;
    }
    if (url.endsWith("/demo")) return demo;
    return json(url.includes("/tickets") ? [ticket] : {});
  });
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

async function openDemo() {
  render(<App />);
  const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
  await user.click(screen.getByRole("button", { name: "Open the demo" }));
}

test("the demo opens without a password as soon as the server is awake", async () => {
  // The first one is asked when the page opens, the others after the click.
  health = [new TypeError("no answer"), new TypeError("no answer"), page];
  await openDemo();
  expect(screen.getByText(/has to wake up first/)).toBeTruthy();
  await vi.advanceTimersByTimeAsync(7000);
  await screen.findByRole("button", { name: /Return/ });
  expect(screen.getByText(/Nothing is really sent/)).toBeTruthy();
  expect(calls.filter((call) => call.endsWith("/health"))).toHaveLength(4);
  expect(calls).toContain("POST https://api.example.com/demo");
});

test("a server that stays asleep doesn't keep the visitor waiting forever", async () => {
  health = Array(100).fill(new TypeError("no answer"));
  await openDemo();
  await vi.advanceTimersByTimeAsync(190_000);
  expect((await screen.findByRole("alert")).textContent).toMatch("didn't wake up");
  expect(screen.getByRole("button", { name: "Open the demo" }).disabled).toBe(false);
});

test("a full demo shows the server's message", async () => {
  demo = json({ detail: "Please come back in an hour." }, 429);
  await openDemo();
  expect((await screen.findByRole("alert")).textContent).toBe("Please come back in an hour.");
});

test("leaving the demo goes back to its first page", async () => {
  await openDemo();
  await userEvent.click(await screen.findByRole("button", { name: "Leave the demo" }));
  screen.getByRole("button", { name: "Open the demo" });
  expect(sessionStorage.length).toBe(0);
});
