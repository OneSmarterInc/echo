import EmailPreview from "./EmailPreview";
import { useState, type FormEvent } from "react";
import Papa from "papaparse";
import { Upload, Check, ShieldCheck, Plus } from "lucide-react";
import { Field, Drawer, Badge } from "./ui";
import {
  uid,
  emailKey,
  validEmail,
  type Group,
  type Sender,
  type Account,
  type Template,
  type State,
} from "./model";
export type Modal =
  | { kind: "group" }
  | { kind: "sender"; value?: Sender }
  | { kind: "account"; value?: Account }
  | { kind: "template"; value?: Template }
  | { kind: "suppress" };
export default function Forms({
  modal,
  state,
  close,
  commit,
  testSender,
}: {
  modal: Modal;
  state: State;
  close: () => void;
  commit: (patch: Partial<State>, message: string) => void;
  testSender: (id: string) => Promise<void>;
}) {
  const [name, setName] = useState(
    modal.kind === "sender" ||
      modal.kind === "account" ||
      modal.kind === "template"
      ? modal.value?.name || ""
      : "",
  );
  const [email, setEmail] = useState(
    modal.kind === "sender" || modal.kind === "account"
      ? modal.value?.email || ""
      : "",
  );
  const [error, setError] = useState("");
  const [provider, setProvider] = useState(
    modal.kind === "sender" ? modal.value?.provider || "IONOS" : "IONOS",
  );
  const [host, setHost] = useState(
    modal.kind === "sender"
      ? modal.value?.host || "smtp.ionos.com"
      : "smtp.ionos.com",
  );
  const [imap, setImap] = useState(
    modal.kind === "sender"
      ? modal.value?.imap || "imap.ionos.com"
      : "imap.ionos.com",
  );
  const [port, setPort] = useState(
    modal.kind === "sender" ? modal.value?.port || 465 : 465,
  );
  const [limit, setLimit] = useState(
    modal.kind === "sender" ? modal.value?.limit || 45 : 45,
  );
  const [tested, setTested] = useState(false);
  const [role, setRole] = useState<"Admin" | "User">(
    modal.kind === "account" ? modal.value?.role || "User" : "User",
  );
  const [assigned, setAssigned] = useState<string[]>(
    modal.kind === "account" ? modal.value?.senderIds || [] : [],
  );
  const [subject, setSubject] = useState(
    modal.kind === "template" ? modal.value?.subject || "" : "",
  );
  const [body, setBody] = useState(
    modal.kind === "template" ? modal.value?.body || "" : "",
  );
  const [password, setPassword] = useState("");
  const [testing, setTesting] = useState(false);
  const [signatureHtml, setSignatureHtml] = useState(
    modal.kind === "sender" ? modal.value?.signatureHtml || "" : "",
  );
  const [signatureCss, setSignatureCss] = useState(
    modal.kind === "sender" ? modal.value?.signatureCss || "" : "",
  );
  const [manual, setManual] = useState("");
  const [rows, setRows] = useState<Record<string, string>[]>([]);
  const [column, setColumn] = useState("email");
  const [filename, setFilename] = useState("");
  const [reason, setReason] = useState("Manual block");
  function submit(e: FormEvent) {
    e.preventDefault();
    setError("");
    if (modal.kind === "sender") {
      if (
        !name.trim() ||
        !validEmail(email) ||
        !host.trim() ||
        !imap.trim() ||
        limit < 1
      ) {
        setError(
          "Enter a name, valid email, both server names, and a positive daily limit.",
        );
        return;
      }
      if (
        state.senders.some(
          (s) =>
            emailKey(s.email) === emailKey(email) && s.id !== modal.value?.id,
        )
      ) {
        setError("That sender is already connected.");
        return;
      }
      const sender: Sender = {
        id: modal.value?.id || uid(),
        name: name.trim(),
        email: emailKey(email),
        provider,
        host,
        imap,
        port,
        limit,
        signatureHtml,
        signatureCss,
        sent: modal.value?.sent || 0,
        status: tested ? "Ready" : modal.value?.status || "Not connected",
        ...(password ? { password } : {}),
      };
      commit(
        {
          senders: modal.value
            ? state.senders.map((s) => (s.id === sender.id ? sender : s))
            : [...state.senders, sender],
        },
        "Saving sender configuration. Reopen Manage to test the saved connection.",
      );
    } else if (modal.kind === "group") {
      const seen = new Set<string>();
      const contacts: Group["contacts"] = [];
      const entries = [
        ...rows.map((r) => ({
          email: r[column] || "",
          name: r.name || r.first_name || "",
          company: r.company || "",
        })),
        ...manual
          .split(/[\n,;]+/)
          .filter(Boolean)
          .map((email) => ({ email, name: "", company: "" })),
      ];
      let invalid = 0;
      for (const r of entries) {
        const email = emailKey(r.email);
        if (!validEmail(email)) {
          invalid++;
          continue;
        }
        if (seen.has(email)) continue;
        seen.add(email);
        contacts.push({
          id: uid(),
          email,
          name: r.name || email.split("@")[0],
          company: r.company,
        });
      }
      if (!name.trim() || !contacts.length) {
        setError("Give the group a name and add at least one valid email.");
        return;
      }
      commit(
        {
          groups: [
            ...state.groups,
            {
              id: uid(),
              name: name.trim(),
              description: "Imported contacts",
              contacts,
            },
          ],
        },
        `Group created with ${contacts.length} contacts. ${invalid} invalid rows skipped.`,
      );
    } else if (modal.kind === "account") {
      if (!name.trim() || !validEmail(email)) {
        setError("Enter a name and valid login email.");
        return;
      }
      if (
        state.accounts.some(
          (a) =>
            emailKey(a.email) === emailKey(email) && a.id !== modal.value?.id,
        )
      ) {
        setError("An account with this email already exists.");
        return;
      }
      if (
        modal.value?.role === "Admin" &&
        role === "User" &&
        state.accounts.filter((a) => a.active && a.role === "Admin").length ===
          1
      ) {
        setError("Keep at least one active administrator.");
        return;
      }
      const account: Account = {
        id: modal.value?.id || uid(),
        name,
        email: emailKey(email),
        role,
        active: modal.value?.active ?? true,
        senderIds: assigned,
        ...(password ? { password } : {}),
      };
      commit(
        {
          accounts: modal.value
            ? state.accounts.map((a) => (a.id === account.id ? account : a))
            : [...state.accounts, account],
        },
        "Saving account securely on the server.",
      );
    } else if (modal.kind === "template") {
      if (!name.trim() || !subject.trim() || !body.trim()) {
        setError("Add a name, subject, and message.");
        return;
      }
      const template: Template = {
        id: modal.value?.id || uid(),
        name,
        subject,
        body,
      };
      commit(
        {
          templates: modal.value
            ? state.templates.map((t) => (t.id === template.id ? template : t))
            : [...state.templates, template],
        },
        "Template saved. Existing campaigns are unchanged.",
      );
    } else {
      if (!validEmail(email)) {
        setError("Enter a valid email address.");
        return;
      }
      if (
        state.suppression.some((s) => emailKey(s.email) === emailKey(email))
      ) {
        setError("This address is already suppressed.");
        return;
      }
      commit(
        {
          suppression: [
            ...state.suppression,
            { email: emailKey(email), reason },
          ],
        },
        "Address suppressed across all campaigns.",
      );
    }
  }
  const titles = {
    group: "Create recipient group",
    sender:
      modal.kind === "sender" && modal.value
        ? "Edit sender"
        : "Add sender account",
    account:
      modal.kind === "account" && modal.value
        ? "Edit account"
        : "Create account",
    template:
      modal.kind === "template" && modal.value
        ? "Edit template"
        : "Create template",
    suppress: "Block an email address",
  };
  return (
    <Drawer
      title={titles[modal.kind]}
      description={
        modal.kind === "sender"
          ? "Your existing mailbox. No MX changes."
          : modal.kind === "account"
            ? "Manage who can use Echo and which senders they can access."
            : undefined
      }
      close={close}
    >
      <form onSubmit={submit} className="stack">
        {modal.kind !== "suppress" && (
          <Field
            label={
              modal.kind === "group"
                ? "Group name"
                : modal.kind === "sender"
                  ? "Account label"
                  : "Name"
            }
          >
            <input
              autoFocus
              required
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder={
                modal.kind === "group" ? "e.g. December introductions" : "Name"
              }
            />
          </Field>
        )}
        {(modal.kind === "sender" ||
          modal.kind === "account" ||
          modal.kind === "suppress") && (
          <Field
            label={modal.kind === "account" ? "Login email" : "Email address"}
          >
            <input
              required
              type="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="name@company.example"
            />
          </Field>
        )}
        {modal.kind === "sender" && (
          <>
            <Field label="Provider">
              <select
                value={provider}
                onChange={(e) => {
                  setProvider(e.target.value);
                  setTested(false);
                  setHost(
                    e.target.value === "IONOS"
                      ? "smtp.ionos.com"
                      : e.target.value === "Namecheap Private Email"
                        ? "mail.privateemail.com"
                        : "",
                  );
                  setImap(
                    e.target.value === "IONOS"
                      ? "imap.ionos.com"
                      : e.target.value === "Namecheap Private Email"
                        ? "mail.privateemail.com"
                        : "",
                  );
                }}
              >
                {[
                  "IONOS",
                  "PrivateMail",
                  "Namecheap Private Email",
                  "Other",
                ].map((p) => (
                  <option key={p}>{p}</option>
                ))}
              </select>
            </Field>
            <div className="form-grid">
              <Field label="Outgoing server">
                <input
                  required
                  value={host}
                  onChange={(e) => {
                    setHost(e.target.value);
                    setTested(false);
                  }}
                />
              </Field>
              <Field label="Port & security">
                <select
                  value={port}
                  onChange={(e) => {
                    setPort(Number(e.target.value));
                    setTested(false);
                  }}
                >
                  <option value={465}>465 · TLS</option>
                  <option value={587}>587 · STARTTLS</option>
                </select>
              </Field>
            </div>
            <Field
              label="Incoming IMAP server"
              hint="Used to find campaign replies and bounce reports. Port 993 with TLS."
            >
              <input
                required
                value={imap}
                onChange={(e) => {
                  setImap(e.target.value);
                  setTested(false);
                }}
              />
            </Field>
            <Field
              label="Mailbox password"
              hint="Encrypted on the server. Leave blank to keep the saved password."
            >
              <input
                type="password"
                autoComplete="new-password"
                required={!modal.value}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
              />
            </Field>
            <Field
              label="Daily sending cap"
              hint="Your configured cap, not a delivery guarantee."
            >
              <input
                type="number"
                min="1"
                max="10000"
                value={limit}
                onChange={(e) => setLimit(Number(e.target.value))}
              />
            </Field>
            <button
              type="button"
              disabled={
                !modal.value ||
                testing ||
                !!password ||
                host !== modal.value.host ||
                imap !== modal.value.imap ||
                port !== modal.value.port ||
                email !== modal.value.email
              }
              onClick={async () => {
                if (!modal.value) return;
                setTesting(true);
                try {
                  await testSender(modal.value.id);
                  setTested(true);
                  setError("");
                } catch (e) {
                  setError(String(e));
                } finally {
                  setTesting(false);
                }
              }}
            >
              <ShieldCheck size={16} />
              {testing ? "Testing SMTP and IMAP…" : "Test saved connection"}
            </button>
            <small>
              Save changed settings before testing. Both SMTP and IMAP must
              succeed.
            </small>
            {tested && (
              <div className="success">
                <Check size={16} />
                SMTP and IMAP connection tests passed.
              </div>
            )}
            <details open>
              <summary>Email signature</summary>
              <Field label="Signature HTML">
                <textarea
                  value={signatureHtml}
                  onChange={(e) => setSignatureHtml(e.target.value)}
                  placeholder="<p>Best,<br>Ammar</p>"
                />
              </Field>
              <Field label="Signature CSS">
                <textarea
                  value={signatureCss}
                  onChange={(e) => setSignatureCss(e.target.value)}
                  placeholder="p { color: #dc304c; }"
                />
              </Field>
              {signatureHtml && (
                <EmailPreview
                  html={signatureHtml}
                  css={signatureCss}
                  title="Signature preview"
                />
              )}
            </details>
            <details>
              <summary>Advanced connection details</summary>
              <p>
                Credentials are encrypted server-side and TLS certificates are
                verified. Server addresses must be approved in the deployment
                allowlist. Delivery remains unconfirmed until matching evidence
                arrives.
              </p>
            </details>
          </>
        )}
        {modal.kind === "group" && (
          <>
            <label className="upload">
              <Upload size={25} />
              <strong>Upload a CSV</strong>
              <small>Email, name, and company columns supported</small>
              <input
                type="file"
                accept=".csv,text/csv"
                onChange={(e) => {
                  const file = e.target.files?.[0];
                  if (!file) return;
                  if (file.size > 5 * 1024 * 1024) {
                    setError("Use a CSV smaller than 5 MB.");
                    return;
                  }
                  Papa.parse<Record<string, string>>(file, {
                    header: true,
                    skipEmptyLines: true,
                    complete: (r) => {
                      if (r.errors.length) {
                        setError(`CSV error: ${r.errors[0].message}`);
                        return;
                      }
                      setRows(r.data);
                      setFilename(file.name);
                      const headers = Object.keys(r.data[0] || {});
                      setColumn(
                        headers.find((h) =>
                          h.toLowerCase().includes("email"),
                        ) ||
                          headers[0] ||
                          "email",
                      );
                      setError("");
                    },
                    error: (e) => setError(e.message),
                  });
                }}
              />
            </label>
            {filename && (
              <>
                <div className="success">
                  {filename} · {rows.length} rows
                </div>
                <Field label="Which column contains email addresses?">
                  <select
                    value={column}
                    onChange={(e) => setColumn(e.target.value)}
                  >
                    {Object.keys(rows[0] || {}).map((k) => (
                      <option key={k}>{k}</option>
                    ))}
                  </select>
                </Field>
                <p>
                  {
                    rows.filter((r) => validEmail((r[column] || "").trim()))
                      .length
                  }{" "}
                  valid-format rows. Duplicates are removed during import.
                </p>
              </>
            )}
            <Field
              label="Or add email addresses manually"
              hint="One address per line, or separated by commas."
            >
              <textarea
                rows={6}
                value={manual}
                onChange={(e) => setManual(e.target.value)}
                placeholder={"alex@company.example\njordan@company.example"}
              />
            </Field>
            <div className="subtle-note">
              <ShieldCheck size={16} />
              Suppressed contacts stay blocked, even after import.
            </div>
          </>
        )}
        {modal.kind === "account" && (
          <>
            <Field
              label="Account password"
              hint="At least 12 characters. Leave blank to preserve an existing password."
            >
              <input
                type="password"
                autoComplete="new-password"
                minLength={12}
                required={!modal.value}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
              />
            </Field>
            <Field label="Role">
              <select
                value={role}
                onChange={(e) => setRole(e.target.value as "Admin" | "User")}
              >
                <option>User</option>
                <option>Admin</option>
              </select>
            </Field>
            <p>
              {role === "Admin"
                ? "Admins can manage all workspace records and accounts."
                : "Users can send from assigned mailboxes. Access management is hidden."}
            </p>
            <h3>Sender access</h3>
            {state.senders.map((s) => (
              <label className="choice" key={s.id}>
                <input
                  type="checkbox"
                  checked={assigned.includes(s.id)}
                  onChange={() =>
                    setAssigned(
                      assigned.includes(s.id)
                        ? assigned.filter((id) => id !== s.id)
                        : [...assigned, s.id],
                    )
                  }
                />
                <span>
                  <strong>{s.name}</strong>
                  <small>{s.email}</small>
                </span>
              </label>
            ))}
            <div className="notice">
              Demo account only. Password setup, invitations, sessions, and
              server-side permissions are not enabled.
            </div>
          </>
        )}
        {modal.kind === "template" && (
          <>
            <Field label="Subject">
              <input
                required
                value={subject}
                onChange={(e) => setSubject(e.target.value)}
              />
            </Field>
            <Field label="Message">
              <textarea
                className="message-editor"
                required
                value={body}
                onChange={(e) => setBody(e.target.value)}
              />
            </Field>
            <button
              type="button"
              onClick={() => setBody(body + " {{first_name}}")}
            >
              <Plus size={14} />
              Insert first name
            </button>
          </>
        )}
        {modal.kind === "suppress" && (
          <Field label="Reason">
            <select value={reason} onChange={(e) => setReason(e.target.value)}>
              <option>Manual block</option>
              <option>Unsubscribed</option>
              <option>Hard bounce</option>
            </select>
          </Field>
        )}
        {error && (
          <div role="alert" className="error-banner">
            {error}
          </div>
        )}
        <div className="form-footer">
          <button type="button" onClick={close}>
            Cancel
          </button>
          <button className="primary" type="submit">
            {modal.kind === "suppress"
              ? "Block address"
              : modal.kind === "group"
                ? "Create group"
                : "Save changes"}
          </button>
        </div>
        {modal.kind === "sender" && <Badge>Demo configuration</Badge>}
      </form>
    </Drawer>
  );
}
