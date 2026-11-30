import { Activity } from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";
import { Button, ErrorBox, Field, Input } from "../components/ui";
import { api } from "../lib/api";
import { useApp } from "../lib/app-state";

export default function Login() {
  const { refreshMe } = useApp();
  const [cfg, setCfg] = useState<{ registration_open: boolean; bootstrap: boolean } | null>(null);
  const [mode, setMode] = useState<"login" | "register">("login");
  const [form, setForm] = useState({ email: "", password: "", name: "", organization: "" });
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    api<{ registration_open: boolean; bootstrap: boolean }>("auth/config").then((c) => { setCfg(c); if (c.bootstrap) setMode("register"); }).catch(() => undefined);
  }, []);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      if (mode === "login") await api("auth/login", { body: { email: form.email, password: form.password } });
      else await api("auth/register", { body: form });
      await refreshMe();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const set = (k: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement>) => setForm({ ...form, [k]: e.target.value });
  return (
    <div className="grid min-h-full place-items-center p-4">
      <div className="w-full max-w-sm">
        <div className="mb-6 text-center">
          <div className="mx-auto mb-3 grid size-11 place-items-center rounded-xl bg-[var(--accent)] text-white"><Activity className="size-5" aria-hidden /></div>
          <h1 className="text-lg font-semibold">TestPilot AI</h1>
          <p className="text-sm text-[var(--muted)]">One URL. Intelligent Testing. Better Software.</p>
        </div>
        <form onSubmit={submit} className="space-y-3 rounded-xl border border-[var(--border)] bg-[var(--surface)] p-5">
          {cfg?.bootstrap && <p className="text-xs text-[var(--muted)]">No accounts exist yet. The first account becomes the organization administrator.</p>}
          {mode === "register" && (
            <>
              <Field label="Full name" htmlFor="name"><Input id="name" required value={form.name} onChange={set("name")} autoComplete="name" /></Field>
              <Field label="Organization" htmlFor="org"><Input id="org" required minLength={2} value={form.organization} onChange={set("organization")} /></Field>
            </>
          )}
          <Field label="Email" htmlFor="email"><Input id="email" type="email" required value={form.email} onChange={set("email")} autoComplete="email" /></Field>
          <Field label="Password" htmlFor="password" hint={mode === "register" ? "At least 10 characters with upper and lower case letters and a digit." : undefined}>
            <Input id="password" type="password" required value={form.password} onChange={set("password")} autoComplete={mode === "login" ? "current-password" : "new-password"} />
          </Field>
          <ErrorBox error={error} />
          <Button variant="primary" type="submit" loading={busy} className="w-full">{mode === "login" ? "Sign in" : "Create account"}</Button>
          {cfg?.registration_open && !cfg.bootstrap && (
            <button type="button" className="w-full text-center text-xs text-[var(--accent)] underline" onClick={() => setMode(mode === "login" ? "register" : "login")}>
              {mode === "login" ? "Create a new organization account" : "I already have an account"}
            </button>
          )}
        </form>
        <p className="mt-4 text-center text-xs text-[var(--muted)]">QA testing only for websites you are authorized to test. <a className="underline" href="/legacy">Legacy single-page scan</a></p>
      </div>
    </div>
  );
}
