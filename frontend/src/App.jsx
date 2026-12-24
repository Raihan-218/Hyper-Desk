import { useEffect, useState } from "react";

import { isDemo, isSignedIn, whenSignedOut } from "./api.js";
import Demo from "./Demo.jsx";
import Inbox from "./Inbox.jsx";
import Login from "./Login.jsx";

export default function App() {
  const [signedIn, setSignedIn] = useState(isSignedIn);

  // A login lasts 8 hours. When it runs out, any request can bring the login page back.
  useEffect(() => whenSignedOut(() => setSignedIn(false)), []);

  if (signedIn) return <Inbox />;
  const Start = isDemo ? Demo : Login;
  return <Start onSignedIn={() => setSignedIn(true)} />;
}
