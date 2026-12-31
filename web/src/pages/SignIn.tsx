import { type FormEvent, type ReactNode, useState } from "react";
import { BASE, post } from "../api";
import type { Session } from "../main";
import { Button, Field, Input, Notice, Threads } from "../ui";

const LEFT = ["PostgreSQL", "MySQL", "DynamoDB", "Oracle", "MongoDB"];
const RIGHT = ["Redshift", "SQL Server", "GET /customers", "Snowflake", "POST /orders"];
const WEAVE = [2, 0, 4, 1, 3];

/** A message left by a failed single sign-on. Shown once. */
function takeProblem(): string {
  const found = document.cookie.match(/(?:^|; )dbfabric_problem="?([^;"]*)/);
  if (!found) return "";
  document.cookie = "dbfabric_problem=; max-age=0; path=" + (BASE || "/");
  try { return decodeURIComponent(found[1]); } catch { return ""; }
}

/** The picture beside every form that lets someone in. */
export function Welcoming({ children }: { children: ReactNode }) {
  return (
    <main className="signin">
      <section className="art" aria-hidden="true">
        <div className="threads">
          <ul>{LEFT.map((n, i) => <li key={n} data-end={`l${i}`}>{n}</li>)}</ul>
          <ul>{RIGHT.map((n, i) => <li key={n} data-end={`r${i}`}>{n}</li>)}</ul>
          <Threads lines={WEAVE.map((r, l) => ({ from: `l${l}`, to: `r${r}` }))} />
        </div>
      </section>
      {children}
    </main>
  );
}

export function Terms({ org }: { org: { terms: string; privacy: string } }) {
  if (!org.terms && !org.privacy) return null;
  return <p className="small legal">{org.terms && <a href={org.terms}>Terms of service</a>}{org.privacy && <a href={org.privacy}>Privacy policy</a>}</p>;
}

function Forgot({ session, who, onBack }: { session: Session; who: string; onBack: () => void }) {
  const [name, setName] = useState(who);
  const [sent, setSent] = useState(false);
  const [error, setError] = useState("");
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    try { await post("/forgot", { who: name }); setSent(true); setError(""); } catch (x) { setError((x as Error).message); }
  };
  return (
    <Welcoming><form onSubmit={submit}>
      <img className="logo" src="/logo.svg" alt={session.company} />
      <h1>{sent ? "Look in your inbox" : "Choose a new password"}</h1>
      <p>{sent ? `If ${name} has an account in ${session.org?.name} with a password, a link is on its way. It works for one hour.` : "We send you a link to choose a new one."}</p>
      {!sent && <Field label="User name or email address">{(id) => <Input id={id} required autoFocus autoComplete="username" value={name} onChange={(e) => setName(e.target.value)} />}</Field>}
      {error && <Notice>{error}</Notice>}
      {!sent && <Button type="submit" kind="main">Send the link</Button>}
      <button type="button" className="linkish left" onClick={onBack}>Back to sign-in</button>
    </form></Welcoming>
  );
}

/** Where the links in invitations and forgotten-password emails lead. The secret part is after the #. */
export function ChoosePassword({ session, onDone }: { session: Session; onDone: () => void }) {
  const [token] = useState(() => location.hash.slice(1));
  const [password, setPassword] = useState("");
  const [error, setError] = useState(token ? "" : "This link is not complete. Copy the whole address from the email.");
  const [busy, setBusy] = useState(false);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    try { await post("/welcome", { token, password }); onDone(); } catch (x) { setError((x as Error).message); setBusy(false); }
  };
  return (
    <Welcoming><form onSubmit={submit}>
      <img className="logo" src="/logo.svg" alt={session.company} />
      <h1>Choose your password</h1>
      <p>For your account in {session.org?.name ?? "DB Fabric"}.</p>
      <Field label="New password" help="At least 10 characters.">{(id) => <Input id={id} required autoFocus type="password" minLength={10} maxLength={200} autoComplete="new-password" value={password} onChange={(e) => setPassword(e.target.value)} />}</Field>
      {error && <Notice>{error}</Notice>}
      <Button type="submit" kind="main" busy={busy} disabled={!token}>Save and sign in</Button>
      {error && <a href={BASE + "/"}>Go to the sign-in page</a>}
    </form></Welcoming>
  );
}

export function SignIn({ session, onDone }: { session: Session; onDone: () => void }) {
  const [code, setCode] = useState("");
  const [username, setUser] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState(takeProblem);
  const [busy, setBusy] = useState(false);
  const [forgot, setForgot] = useState(false);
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
  if (forgot) return <Forgot session={session} who={username} onBack={() => setForgot(false)} />;
  return (
    <Welcoming>
      <form onSubmit={submit}>
        <img className="logo" src="/logo.svg" alt={session.company} />
        <h1>{session.setup ? "Create your account" : session.org ? `Sign in to ${session.org.name}` : "Sign in to DB Fabric"}</h1>
        <p>{session.setup ? "This is a new installation. The setup code proves that you control the server. The installer printed it." : "Move data between databases and serve it as APIs."}</p>
        {session.setup && <Field label="Setup code">{(id) => <Input id={id} required autoFocus value={code} onChange={(e) => setCode(e.target.value)} />}</Field>}
        <Field label="User name">{(id) => <Input id={id} required autoFocus={!session.setup} autoComplete="username" value={username} onChange={(e) => setUser(e.target.value)} />}</Field>
        <Field label="Password" help={session.setup ? "At least 10 characters." : undefined}>
          {(id) => <Input id={id} required type="password" minLength={session.setup ? 10 : undefined} autoComplete={session.setup ? "new-password" : "current-password"} value={password} onChange={(e) => setPassword(e.target.value)} />}
        </Field>
        {error && <Notice>{error}</Notice>}
        <Button type="submit" kind="main" busy={busy}>{session.setup ? "Create account" : "Sign in"}</Button>
        {session.sso && !session.setup && <a className="btn" href={BASE + "/internal/sso/start"}>Sign in with Microsoft</a>}
        {session.org?.email && <button type="button" className="linkish left" onClick={() => setForgot(true)}>Forgot your password?</button>}
        {session.org && <Terms org={session.org} />}
      </form>
    </Welcoming>
  );
}
