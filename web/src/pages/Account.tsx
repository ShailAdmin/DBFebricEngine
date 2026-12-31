import { type FormEvent, useState } from "react";
import { post } from "../api";
import type { Session } from "../main";
import { Button, Field, Input, Notice, Page, useToast } from "../ui";
import { ROLES } from "./Users";

export function PasswordForm({ label, onDone }: { label: string; onDone?: () => void }) {
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const toast = useToast();
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      await post("/password", { current, new: next });
      setCurrent("");
      setNext("");
      toast("Password changed");
      onDone?.();
    } catch (x) {
      setError((x as Error).message);
    }
    setBusy(false);
  };
  return (
    <form className="panel narrow stack" onSubmit={submit}>
      <Field label="Current password">{(id) => <Input id={id} type="password" required autoComplete="current-password" value={current} onChange={(e) => setCurrent(e.target.value)} />}</Field>
      <Field label="New password" help="At least 10 characters.">{(id) => <Input id={id} type="password" required minLength={10} autoComplete="new-password" value={next} onChange={(e) => setNext(e.target.value)} />}</Field>
      {error && <Notice>{error}</Notice>}
      <div><Button type="submit" kind="main" busy={busy}>{label}</Button></div>
    </form>
  );
}

export function Account({ session }: { session: Session }) {
  const role = ROLES.find((r) => r.id === session.role);
  return (
    <Page title="Account" sub={<>{session.user} is {role?.label === "Admin" ? "an" : "a"} {role?.label.toLowerCase()}. {role?.what}</>}>
      {session.source === "entra" ? <Notice tone="info">You sign in with Microsoft, so your password and role are managed in Entra ID.</Notice> : <>
        <p className="none">Changing your password signs you out everywhere else.</p><PasswordForm label="Change password" /></>}
    </Page>
  );
}
