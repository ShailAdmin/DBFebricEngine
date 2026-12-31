// The hosted service's own pages: for new customers, and for the operator who runs it.
import "@fontsource-variable/schibsted-grotesk";
import "@fontsource-variable/spline-sans-mono";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { server } from "./api";
import { Confirm, Home, SignUp } from "./pages/Front";
import { Operator } from "./pages/Operator";
import "./styles.css";
import { Toasts, usePath } from "./ui";

server.root = "/platform";

function Front() {
  const path = usePath();
  if (path.startsWith("/operator")) return <Operator path={path.slice(9)} />;
  if (path === "/signup") return <SignUp />;
  if (path === "/confirm") return <Confirm />;
  return <Home />;
}

createRoot(document.getElementById("root")!).render(<StrictMode><Toasts><Front /></Toasts></StrictMode>);
