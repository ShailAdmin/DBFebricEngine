import { type FormEvent, useState } from "react";
import { post } from "../api";
import type { Session } from "../main";
import { Button, Field, Input, Notice, Threads } from "../ui";

const LEFT = ["PostgreSQL", "MySQL", "DynamoDB", "Oracle", "MongoDB"];
const RIGHT = ["Redshift", "SQL Server", "GET /customers", "Snowflake", "POST /orders"];
const WEAVE = [2, 0, 4, 1, 3];

/** A message left by a failed single sign-on. Shown once. */
function takeProblem(): string {
  const found = document.cookie.match(/(?:^|; )dbfabric_problem="?([^;"]*)/);
  if (!found) return "";
  document.cookie = "dbfabric_problem=; max-age=0; path=/";
  try { return decodeURIComponent(found[1]); } catch { return ""; }
}

export function SignIn({ session, onDone }: { session: Session; onDone: () => void }) {
  const [code, setCode] = useState("");
  const [username, setUser] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState(takeProblem);
  const [busy, setBusy] = useState(false);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      await post(session.setup ? "/setup" : "/login", session.setup ? { code, username, password } : { username, password });
      onDone();
    } catch (x) {
      setError((x as Error).message);
      setBusy(false);
    }
  };
  return (
    <main className="signin">
      <section className="art" aria-hidden="true">
        <div className="threads">
          <ul>{LEFT.map((n, i) => <li key={n} data-end={`l${i}`}>{n}</li>)}</ul>
          <ul>{RIGHT.map((n, i) => <li key={n} data-end={`r${i}`}>{n}</li>)}</ul>
          <Threads lines={WEAVE.map((r, l) => ({ from: `l${l}`, to: `r${r}` }))} />
        </div>
      </section>
      <form onSubmit={submit}>
        <img className="logo" src="/logo.svg" alt={session.company} />
        <h1>{session.setup ? "Create your account" : "Sign in to DB Fabric"}</h1>
        <p>{session.setup ? "This is a new installation. The setup code proves that you control the server. The installer printed it." : "Move data between databases and serve it as APIs."}</p>
        {session.setup && <Field label="Setup code">{(id) => <Input id={id} required autoFocus value={code} onChange={(e) => setCode(e.target.value)} />}</Field>}
        <Field label="User name">{(id) => <Input id={id} required autoFocus={!session.setup} autoComplete="username" value={username} onChange={(e) => setUser(e.target.value)} />}</Field>
        <Field label="Password" help={session.setup ? "At least 10 characters." : undefined}>
          {(id) => <Input id={id} required type="password" minLength={session.setup ? 10 : undefined} autoComplete={session.setup ? "new-password" : "current-password"} value={password} onChange={(e) => setPassword(e.target.value)} />}
        </Field>
        {error && <Notice>{error}</Notice>}
        <Button type="submit" kind="main" busy={busy}>{session.setup ? "Create account" : "Sign in"}</Button>
        {session.sso && !session.setup && <a className="btn" href="/internal/sso/start">Sign in with Microsoft</a>}
      </form>
    </main>
  );
}
