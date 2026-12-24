import { useEffect, useState } from "react";

import { isSignedIn, whenSignedOut } from "./api.js";
import Inbox from "./Inbox.jsx";
import Login from "./Login.jsx";

export default function App() {
  const [signedIn, setSignedIn] = useState(isSignedIn);

  // A login lasts 8 hours. When it runs out, any request can bring the login page back.
  useEffect(() => whenSignedOut(() => setSignedIn(false)), []);

  return signedIn ? <Inbox /> : <Login onSignedIn={() => setSignedIn(true)} />;
}
