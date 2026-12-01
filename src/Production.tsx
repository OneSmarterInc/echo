import { useEffect, useRef, useState, type SetStateAction } from "react";
import App from "./App";
import { api, changes, mergePending } from "./api";
import type { State } from "./model";
import { Field } from "./ui";

export default function Production() {
  const [authenticated, setAuthenticated] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [state, setView] = useState<State | null>(null);
  const [saving, setSaving] = useState(false);
  const baseline = useRef<State | null>(null);
  const latest = useRef<State | null>(null);
  const busy = useRef(false);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const accept = (value: State) => {
    baseline.current = value;
    latest.current = value;
    setView(value);
  };
  async function refresh() {
    if (
      busy.current ||
      !latest.current ||
      !baseline.current ||
      Object.keys(changes(baseline.current, latest.current)).length
    )
      return;
    try {
      accept(await api<State>("state"));
      setError("");
    } catch (e) {
      setError(String(e));
    }
  }
  useEffect(() => {
    let live = true;
    api<{ authenticated: boolean }>("session")
      .then(async (session) => {
        if (session.authenticated) {
          const value = await api<State>("state");
          if (live) {
            accept(value);
            setAuthenticated(true);
          }
        }
      })
      .catch((e) => {
        if (live) setError(String(e));
      })
      .finally(() => {
        if (live) setLoading(false);
      });
    return () => {
      live = false;
    };
  }, []);
  useEffect(() => {
    if (!authenticated) return;
    const id = setInterval(() => {
      void refresh();
    }, 15000);
    return () => clearInterval(id);
  }, [authenticated]);
  useEffect(
    () => () => {
      if (timer.current) clearTimeout(timer.current);
    },
    [],
  );
  async function flush() {
    if (busy.current || !baseline.current || !latest.current) return false;
    const submitted = latest.current;
    const patch = changes(baseline.current, submitted);
    if (!Object.keys(patch).length) {
      setSaving(false);
      return true;
    }
    busy.current = true;
    setSaving(true);
    try {
      const server = await api<State>("mutate", { patch });
      const pending = changes(submitted, latest.current);
      baseline.current = server;
      latest.current = mergePending(server, pending);
      setView(latest.current);
      setError("");
    } catch (e) {
      setError(
        `Changes were not saved: ${e instanceof Error ? e.message : String(e)}`,
      );
      latest.current = baseline.current;
      setView(baseline.current);
      return false;
    } finally {
      busy.current = false;
      setSaving(false);
    }
    if (
      baseline.current &&
      latest.current &&
      Object.keys(changes(baseline.current, latest.current)).length
    )
      return await flush();
    return true;
  }
  function update(action: SetStateAction<State>) {
    if (!latest.current) return;
    const value =
      typeof action === "function" ? action(latest.current) : action;
    latest.current = value;
    setView(value);
    setSaving(true);
    if (timer.current) clearTimeout(timer.current);
    timer.current = setTimeout(() => void flush(), 500);
  }
  async function operation(path: string, data: unknown) {
    if (!(await flush()))
      throw new Error("Resolve pending save errors before continuing.");
    accept(await api<State>(path, data));
  }
  if (loading)
    return (
      <div className="login">
        <h1>Opening Echo…</h1>
      </div>
    );
  if (!authenticated || !state)
    return (
      <div className="login">
        <div className="brand">
          <img src="/logo.png" alt="OneSmarter" />
          <span>
            Echo<small>by OneSmarter</small>
          </span>
        </div>
        <h1>Welcome back.</h1>
        <p>Sign in to your outreach workspace.</p>
        <form
          className="panel stack"
          onSubmit={async (e) => {
            e.preventDefault();
            setLoading(true);
            try {
              await api("login", { email, password });
              setPassword("");
              accept(await api<State>("state"));
              setAuthenticated(true);
              setError("");
            } catch (e) {
              setError(e instanceof Error ? e.message : String(e));
            } finally {
              setLoading(false);
            }
          }}
        >
          <Field label="Email">
            <input
              required
              type="email"
              autoComplete="username"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
            />
          </Field>
          <Field label="Password">
            <input
              required
              type="password"
              autoComplete="current-password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
          </Field>
          {error && (
            <p role="alert" className="error-banner">
              {error}
            </p>
          )}
          <button className="primary" type="submit">
            Sign in
          </button>
        </form>
      </div>
    );
  return (
    <>
      {error && (
        <div className="server-error" role="alert">
          {error}
          <button onClick={() => setError("")}>Dismiss</button>
        </div>
      )}
      <App
        state={state}
        setState={update}
        saving={saving}
        refresh={() => void refresh()}
        operation={operation}
        signOut={async () => {
          if (!(await flush()))
            throw new Error("Resolve pending save errors before signing out.");
          await api("logout", {});
          setAuthenticated(false);
          setView(null);
          await api("session");
        }}
      />
    </>
  );
}
