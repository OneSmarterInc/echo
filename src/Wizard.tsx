import EmailPreview from "./EmailPreview";
import { templateCss } from "./TemplateStudio";
import { useState } from "react";
import {
  ArrowLeft,
  Check,
  ChevronRight,
  Clock,
  Users,
  Mail,
  ShieldCheck,
  Plus,
  Trash2,
  Eye,
  Save,
  CalendarDays,
} from "lucide-react";
import {
  eligibleAudience,
  estimateDays,
  type State,
  type Campaign,
} from "./model";
import { Badge, Field, Drawer, Next } from "./ui";
type Props = {
  state: State;
  draft: Campaign;
  update: (c: Campaign) => void;
  save: (c: Campaign) => void;
  close: () => void;
  addGroup: () => void;
  addSender: () => void;
  notice: (s: string) => void;
};
export default function Wizard({
  state,
  draft,
  update,
  save,
  close,
  addGroup,
  addSender,
  notice,
}: Props) {
  const [step, setStep] = useState(0);
  const [selected, setSelected] = useState(0);
  const [preview, setPreview] = useState(false);
  const [error, setError] = useState("");
  const patch = (p: Partial<Campaign>) => update({ ...draft, ...p });
  const audience = eligibleAudience(
    state.groups,
    draft.groupIds,
    state.suppression,
    draft.excludeRecent,
  );
  const senders = state.senders.filter(
    (s) => draft.senderIds.includes(s.id) && s.status === "Ready",
  );
  const days = estimateDays(
    audience.contacts.length,
    draft.steps,
    senders,
    draft.interval,
    draft.windowStart,
    draft.windowEnd,
  );
  const toggle = (ids: string[], id: string) =>
    ids.includes(id) ? ids.filter((x) => x !== id) : [...ids, id];
  function validate(n: number) {
    if (
      n >= 0 &&
      (!draft.name.trim() || !audience.contacts.length || !senders.length)
    )
      return "Add a name, an eligible audience, and at least one ready sender.";
    if (n >= 1 && draft.steps.some((s) => !s.subject.trim() || !s.body.trim()))
      return "Every email needs a subject and message.";
    if (
      n === 2 &&
      (draft.windowEnd <= draft.windowStart ||
        draft.interval < 1 ||
        !draft.timezone.trim())
    )
      return "Check your sending hours, time zone, and timing.";
    if (n === 2 && draft.start && Date.parse(draft.start) <= Date.now())
      return "Choose a start time in the future, or clear it to start now.";
    return "";
  }
  function next() {
    const err = validate(step);
    setError(err);
    if (err) return;
    if (step < 2) setStep(step + 1);
    else
      save({
        ...draft,
        audience: audience.contacts,
        status: draft.start ? "Scheduled" : "Running",
      });
  }
  const editStep = (
    key: "subject" | "body" | "delay",
    value: string | number,
  ) =>
    patch({
      steps: draft.steps.map((s, i) =>
        i === selected ? { ...s, [key]: value } : s,
      ),
    });
  return (
    <div className="wizard">
      <div className="wizard-title">
        <button
          className="icon-button"
          onClick={close}
          aria-label="Back to campaigns"
        >
          <ArrowLeft size={19} />
        </button>
        <div>
          <h1>New campaign</h1>
          <p>A thoughtful message. The right people. Your timing.</p>
        </div>
        <Badge>Draft</Badge>
      </div>
      <nav className="stepper" aria-label="Campaign steps">
        {["Audience & Senders", "Email Sequence", "Review & Schedule"].map(
          (t, i) => (
            <button
              key={t}
              className={step === i ? "current" : step > i ? "done" : ""}
              onClick={() => {
                if (i <= step || (i === step + 1 && !validate(step))) {
                  setStep(i);
                  setError("");
                } else setError(validate(step));
              }}
            >
              <span>{step > i ? <Check size={15} /> : i + 1}</span>
              <b>{t}</b>
              {i < 2 && <ChevronRight size={15} />}
            </button>
          ),
        )}
      </nav>
      <div className="wizard-grid">
        <div className="wizard-main">
          {step === 0 && (
            <>
              <section className="panel">
                <Field label="Campaign name">
                  <input
                    value={draft.name}
                    onChange={(e) => patch({ name: e.target.value })}
                    placeholder="e.g. December introductions"
                  />
                </Field>
              </section>
              <section className="panel">
                <div className="section-heading">
                  <div>
                    <h2>Who would you like to reach?</h2>
                    <p>Choose groups or add a new audience.</p>
                  </div>
                  <button onClick={addGroup}>
                    <Plus size={15} />
                    Add contacts
                  </button>
                </div>
                <div className="choice-list">
                  {state.groups.map((g) => (
                    <label
                      className={`choice ${draft.groupIds.includes(g.id) ? "selected" : ""}`}
                      key={g.id}
                    >
                      <input
                        type="checkbox"
                        checked={draft.groupIds.includes(g.id)}
                        onChange={() =>
                          patch({ groupIds: toggle(draft.groupIds, g.id) })
                        }
                      />
                      <span className="choice-icon">
                        <Users size={19} />
                      </span>
                      <span className="grow">
                        <strong>{g.name}</strong>
                        <small>{g.description}</small>
                      </span>
                      <span className="count">
                        {g.contacts.length.toLocaleString()}
                        <small>contacts</small>
                      </span>
                    </label>
                  ))}
                </div>
                <div className="safety">
                  <label className="switch-row">
                    <span>
                      <strong>Give recent contacts a little space</strong>
                      <small>Skip people messaged in the last 30 days.</small>
                    </span>
                    <input
                      role="switch"
                      type="checkbox"
                      checked={draft.excludeRecent}
                      onChange={(e) =>
                        patch({ excludeRecent: e.target.checked })
                      }
                    />
                  </label>
                  <div className="always">
                    <ShieldCheck size={16} />
                    <span>
                      Unsubscribed and bounced contacts are always skipped.
                    </span>
                  </div>
                </div>
              </section>
              <section className="panel">
                <div className="section-heading">
                  <div>
                    <h2>Choose your senders</h2>
                    <p>Emails are spaced out across your selected mailboxes.</p>
                  </div>
                  <button onClick={addSender}>
                    <Plus size={15} />
                    Add sender
                  </button>
                </div>
                <div className="sender-choices">
                  {state.senders.map((s) => (
                    <label
                      className={`choice ${draft.senderIds.includes(s.id) ? "selected" : ""}`}
                      key={s.id}
                    >
                      <input
                        type="checkbox"
                        disabled={s.status !== "Ready"}
                        checked={draft.senderIds.includes(s.id)}
                        onChange={() =>
                          patch({ senderIds: toggle(draft.senderIds, s.id) })
                        }
                      />
                      <div className="grow">
                        <strong>{s.name}</strong>
                        <small>{s.email}</small>
                      </div>
                      <div className="sender-limit">
                        <Badge tone={s.status === "Ready" ? "green" : "amber"}>
                          {s.status}
                        </Badge>
                        <small>{s.limit} emails / day</small>
                      </div>
                    </label>
                  ))}
                </div>
                <div className="subtle-note">
                  <Mail size={16} />
                  Balanced sending. Follow-ups stay with the original sender.
                </div>
              </section>
            </>
          )}
          {step === 1 && (
            <section className="panel sequence-panel">
              <div className="section-heading">
                <div>
                  <h2>Make your introduction</h2>
                  <p>Keep it personal, clear, and easy to reply to.</p>
                </div>
                <button onClick={() => setPreview(true)}>
                  <Eye size={15} />
                  Preview
                </button>
              </div>
              <div className="sequence-layout">
                <div className="sequence-nav">
                  {draft.steps.map((_, i) => (
                    <button
                      className={selected === i ? "active" : ""}
                      key={i}
                      onClick={() => setSelected(i)}
                    >
                      <Mail size={16} />
                      <span>{i === 0 ? "First email" : `Follow-up ${i}`}</span>
                      {i > 0 && (
                        <small>After {draft.steps[i].delay} days</small>
                      )}
                    </button>
                  ))}
                  <button
                    className="text-button"
                    onClick={() => {
                      patch({
                        steps: [
                          ...draft.steps,
                          {
                            subject: "Following up",
                            body: "Hi {{first_name}},\n\nJust checking in on my previous email. Would this be useful for your team?\n\nBest,\nAmmar",
                            delay: 3,
                          },
                        ],
                      });
                      setSelected(draft.steps.length);
                    }}
                  >
                    <Plus size={16} />
                    Add follow-up
                  </button>
                </div>
                <div className="editor">
                  <Field label="Use a template">
                    <select
                      defaultValue=""
                      onChange={(e) => {
                        const t = state.templates.find(
                          (t) => t.id === e.target.value,
                        );
                        if (t)
                          patch({
                            steps: draft.steps.map((s, i) =>
                              i === selected
                                ? {
                                    ...s,
                                    ...t,
                                    templateId: t.id,
                                    delay: s.delay,
                                  }
                                : s,
                            ),
                          });
                      }}
                    >
                      <option value="">Start with your own message</option>
                      {state.templates.map((t) => (
                        <option key={t.id} value={t.id}>
                          {t.name}
                        </option>
                      ))}
                    </select>
                  </Field>
                  {selected > 0 && (
                    <div className="inline-fields">
                      <Field label="Wait days">
                        <input
                          type="number"
                          min="1"
                          max="90"
                          value={draft.steps[selected].delay}
                          onChange={(e) =>
                            editStep(
                              "delay",
                              Math.max(1, Number(e.target.value)),
                            )
                          }
                        />
                      </Field>
                      <button
                        className="icon-button danger"
                        aria-label="Remove follow-up"
                        onClick={() => {
                          patch({
                            steps: draft.steps.filter((_, i) => i !== selected),
                          });
                          setSelected(0);
                        }}
                      >
                        <Trash2 size={16} />
                      </button>
                    </div>
                  )}
                  <Field label="Subject">
                    <input
                      value={draft.steps[selected].subject}
                      onChange={(e) => editStep("subject", e.target.value)}
                    />
                  </Field>
                  {draft.steps[selected].format === "html" && (
                    <>
                      <Field label="Email HTML">
                        <textarea
                          className="code-editor"
                          value={draft.steps[selected].html || ""}
                          onChange={(e) =>
                            patch({
                              steps: draft.steps.map((s, i) =>
                                i === selected
                                  ? { ...s, html: e.target.value }
                                  : s,
                              ),
                            })
                          }
                        />
                      </Field>
                      <Field label="Email CSS">
                        <textarea
                          value={draft.steps[selected].css || ""}
                          onChange={(e) =>
                            patch({
                              steps: draft.steps.map((s, i) =>
                                i === selected
                                  ? { ...s, css: e.target.value }
                                  : s,
                              ),
                            })
                          }
                        />
                      </Field>
                    </>
                  )}
                  <Field label="Message">
                    <textarea
                      className="message-editor"
                      value={draft.steps[selected].body}
                      onChange={(e) => editStep("body", e.target.value)}
                    />
                  </Field>
                  <div className="editor-footer">
                    <button
                      onClick={() =>
                        editStep(
                          "body",
                          draft.steps[selected].body + " {{first_name}}",
                        )
                      }
                    >
                      Insert first name
                    </button>
                    <small>Fallback: “there”</small>
                  </div>
                </div>
              </div>
              <div className="always">
                <ShieldCheck size={16} />
                Follow-ups stop when someone replies, unsubscribes, or bounces.
              </div>
            </section>
          )}
          {step === 2 && (
            <>
              <section className="panel">
                <div className="section-heading">
                  <div>
                    <h2>A final look before you send</h2>
                    <p>{draft.name}</p>
                  </div>
                  <button onClick={() => setPreview(true)}>
                    <Eye size={15} />
                    Preview email
                  </button>
                </div>
                <div className="review-row">
                  <Users size={19} />
                  <div className="grow">
                    <strong>
                      {audience.contacts.length.toLocaleString()} recipients
                    </strong>
                    <small>
                      {draft.groupIds.length} groups · duplicates and exclusions
                      removed
                    </small>
                  </div>
                  <button className="text-button" onClick={() => setStep(0)}>
                    Edit
                  </button>
                </div>
                <div className="review-row">
                  <Mail size={19} />
                  <div className="grow">
                    <strong>
                      {draft.steps.length} email
                      {draft.steps.length > 1 ? "s" : ""} in your sequence
                    </strong>
                    <small>{draft.steps[0].subject}</small>
                  </div>
                  <button className="text-button" onClick={() => setStep(1)}>
                    Edit
                  </button>
                </div>
              </section>
              <section className="panel">
                <h2>When should we send?</h2>
                <p>
                  Stay within your working hours, with a little space between
                  emails.
                </p>
                <div className="form-grid">
                  <Field
                    label="Start time"
                    hint="Leave blank to start when you launch."
                  >
                    <input
                      type="datetime-local"
                      value={draft.start}
                      onChange={(e) => patch({ start: e.target.value })}
                    />
                  </Field>
                  <Field label="Time zone">
                    <select
                      value={draft.timezone}
                      onChange={(e) => patch({ timezone: e.target.value })}
                    >
                      {Array.from(
                        new Set([
                          draft.timezone,
                          "Asia/Calcutta",
                          "UTC",
                          "America/New_York",
                          "Europe/London",
                        ]),
                      ).map((t) => (
                        <option key={t}>{t}</option>
                      ))}
                    </select>
                  </Field>
                  <Field label="Send from">
                    <input
                      type="time"
                      value={draft.windowStart}
                      onChange={(e) => patch({ windowStart: e.target.value })}
                    />
                  </Field>
                  <Field label="Send until">
                    <input
                      type="time"
                      value={draft.windowEnd}
                      onChange={(e) => patch({ windowEnd: e.target.value })}
                    />
                  </Field>
                </div>
                <label className="check-line">
                  <input
                    type="checkbox"
                    checked={draft.weekdays}
                    onChange={(e) => patch({ weekdays: e.target.checked })}
                  />
                  Weekdays only
                </label>
                <details>
                  <summary>Advanced sending settings</summary>
                  <Field label="Seconds between emails, per sender">
                    <input
                      type="number"
                      min="30"
                      value={draft.interval}
                      onChange={(e) =>
                        patch({
                          interval: Math.max(30, Number(e.target.value)),
                        })
                      }
                    />
                  </Field>
                  <p>
                    Mailbox daily limits still apply. Smart send timing spaces
                    messages; it does not guarantee inbox delivery.
                  </p>
                </details>
              </section>
              <section className="panel">
                <h2>Pre-send checklist</h2>
                {[
                  "Audience selected and duplicates removed",
                  "Unsubscribed and bounced contacts excluded",
                  "Sender mailboxes selected",
                  "Follow-ups stop when a contact replies",
                ].map((t) => (
                  <div className="check-item" key={t}>
                    <Check size={16} />
                    {t}
                  </div>
                ))}
                <div className="notice">
                  Launching schedules real email. Review your audience, sender
                  accounts, and message before continuing.
                </div>
              </section>
            </>
          )}
        </div>
        <aside className="campaign-summary">
          <div className="summary-heading">
            <span className="summary-icon">
              <CalendarDays size={21} />
            </span>
            <h2>Your campaign</h2>
          </div>
          <dl>
            <div>
              <dt>Audience</dt>
              <dd>
                {audience.contacts.length.toLocaleString()}
                <small>eligible contacts</small>
              </dd>
            </div>
            <div>
              <dt>Senders</dt>
              <dd>
                {senders.length}
                <small>
                  {senders.reduce((n, s) => n + s.limit, 0)} emails / day
                  maximum
                </small>
              </dd>
            </div>
            <div>
              <dt>Sequence</dt>
              <dd>
                {draft.steps.length}
                <small>
                  email{draft.steps.length > 1 ? "s" : ""} per recipient
                </small>
              </dd>
            </div>
            <div>
              <dt>Estimated duration</dt>
              <dd>
                {days ? `~${days} days` : "—"}
                <small>
                  {draft.weekdays ? "sending weekdays" : "sending days"}
                </small>
              </dd>
            </div>
          </dl>
          <div className="summary-note">
            <Clock size={16} />
            <p>
              Estimate includes follow-ups and spacing. Replies, shared
              capacity, and pauses can change the finish date.
            </p>
          </div>
          {(audience.duplicates > 0 || audience.excluded > 0) && (
            <p className="summary-exclusions">
              {audience.duplicates} duplicates removed · {audience.excluded}{" "}
              contacts skipped
            </p>
          )}
          <div className="summary-bottom">
            <ShieldCheck size={17} />
            <span>Your recipients stay in control.</span>
          </div>
        </aside>
      </div>
      {error && (
        <div className="error-banner" role="alert">
          {error}
        </div>
      )}
      <footer className="wizard-footer">
        <div>
          <button
            onClick={() => {
              save({ ...draft, audience: audience.contacts, status: "Draft" });
              notice("Saving draft to your account…");
            }}
          >
            <Save size={15} />
            Save as draft
          </button>
          <span className="muted saved">
            Draft changes saved to your account
          </span>
        </div>
        <div>
          {step > 0 && (
            <button onClick={() => setStep(step - 1)}>
              <ArrowLeft size={16} />
              Back
            </button>
          )}
          <Next onClick={next}>
            {step === 0
              ? "Continue to sequence"
              : step === 1
                ? "Review & schedule"
                : draft.start
                  ? "Schedule campaign"
                  : "Launch campaign"}
          </Next>
        </div>
      </footer>
      {preview && (
        <Drawer
          title="Email preview"
          description="Example personalization"
          close={() => setPreview(false)}
        >
          <div className="email-preview">
            <small>From {senders[0]?.email || "your selected sender"}</small>
            <h3>
              {draft.steps[selected]?.subject.replaceAll(
                "{{first_name}}",
                audience.contacts[0]?.name.split(" ")[0] || "there",
              )}
            </h3>
            {draft.steps[selected]?.format === "html" ? (
              <EmailPreview
                html={(draft.steps[selected].html || "").replaceAll(
                  "{{first_name}}",
                  audience.contacts[0]?.name.split(" ")[0] || "there",
                )}
                css={templateCss(draft.steps[selected])}
              />
            ) : (
              <p>
                {draft.steps[selected]?.body.replaceAll(
                  "{{first_name}}",
                  audience.contacts[0]?.name.split(" ")[0] || "there",
                )}
              </p>
            )}
            <small>Unsubscribe</small>
          </div>
        </Drawer>
      )}
    </div>
  );
}
