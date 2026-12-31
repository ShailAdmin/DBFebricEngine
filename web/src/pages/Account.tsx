import { type FormEvent, useState } from "react";
import { post } from "../api";
import { Button, Field, Input, Notice, Page, useToast } from "../ui";

export function Account() {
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
    } catch (x) {
      setError((x as Error).message);
    }
    setBusy(false);
  };
  return (
    <Page title="Account" sub="Changing your password signs you out everywhere else.">
      <form className="panel narrow stack" onSubmit={submit}>
        <Field label="Current password">{(id) => <Input id={id} type="password" required autoComplete="current-password" value={current} onChange={(e) => setCurrent(e.target.value)} />}</Field>
        <Field label="New password" help="At least 10 characters.">{(id) => <Input id={id} type="password" required minLength={10} autoComplete="new-password" value={next} onChange={(e) => setNext(e.target.value)} />}</Field>
        {error && <Notice>{error}</Notice>}
        <div><Button type="submit" kind="main" busy={busy}>Change password</Button></div>
      </form>
    </Page>
  );
}
