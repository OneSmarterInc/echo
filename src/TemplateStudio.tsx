import { useState } from "react";
import { Header, Field, download, Badge } from "./ui";
import EmailPreview from "./EmailPreview";
import { uid, type Template, type Campaign } from "./model";

const starter =
  '<div class="email-card">\n  <p class="brand">ONESMARTER ECHO</p>\n  <h1>A better conversation starts here.</h1>\n  <p>Hi {{first_name}},</p>\n  <p>We would love to learn more about your team.</p>\n  <a class="cta" href="https://example.com">Let’s connect</a>\n  <p>Best,<br>Ammar</p>\n</div>';
const starterCss =
  ".email-card { padding: 32px; border: 1px solid #e3e5ea; border-radius: 12px; }\n.brand { color: var(--accent); font-size: 12px; font-weight: bold; }\nh1 { font-size: 28px; line-height: 1.2; }\n.cta { display: inline-block; padding: 12px 22px; background: var(--accent); color: white; border-radius: var(--radius); text-decoration: none; }";

export default function TemplateStudio({
  templates,
  campaigns,
  save,
  useTemplate,
}: {
  templates: Template[];
  campaigns: Campaign[];
  save: (t: Template) => void;
  useTemplate: (t: Template) => void;
}) {
  const [draft, setDraft] = useState<Template | null>(null);
  const [search, setSearch] = useState("");
  const [mobile, setMobile] = useState(false);
  const [tab, setTab] = useState("HTML");
  const [error, setError] = useState("");
  const patch = (p: Partial<Template>) =>
    setDraft((d) => (d ? { ...d, ...p } : d));
  const uses = (id: string) =>
    campaigns.filter((c) => c.steps.some((s) => s.templateId === id)).length;
  if (draft)
    return (
      <>
        <Header
          title="Template studio"
          description="Write, style, and preview your email in one place."
          action={
            <>
              <button
                onClick={() => {
                  if (
                    window.confirm(
                      "Leave the editor? Unsaved changes will be discarded.",
                    )
                  )
                    setDraft(null);
                }}
              >
                Back to templates
              </button>
              <button
                className="primary"
                onClick={() => {
                  if (
                    !draft.name.trim() ||
                    !draft.subject.trim() ||
                    !draft.body.trim() ||
                    (draft.format === "html" && !draft.html?.trim())
                  ) {
                    setError(
                      "Add a name, subject, plain-text message, and HTML for HTML emails.",
                    );
                    return;
                  }
                  save(draft);
                  setDraft(null);
                }}
              >
                Save template
              </button>
            </>
          }
        />
        {error && (
          <div role="alert" className="error-banner">
            {error}
          </div>
        )}
        <div className="studio-grid">
          <section className="panel">
            <div className="form-grid">
              <Field label="Template name">
                <input
                  value={draft.name}
                  onChange={(e) => patch({ name: e.target.value })}
                />
              </Field>
              <Field label="Email format">
                <select
                  value={draft.format || "text"}
                  onChange={(e) =>
                    patch({
                      format: e.target.value as "text" | "html",
                      html: draft.html || starter,
                      css: draft.css || starterCss,
                    })
                  }
                >
                  <option value="text">Plain text</option>
                  <option value="html">HTML + CSS</option>
                </select>
              </Field>
            </div>
            <Field label="Subject">
              <input
                value={draft.subject}
                onChange={(e) => patch({ subject: e.target.value })}
              />
            </Field>
            <div className="tabs">
              {(draft.format === "html"
                ? ["HTML", "CSS", "Plain text"]
                : ["Plain text"]
              ).map((t) => (
                <button
                  key={t}
                  aria-pressed={
                    (draft.format === "html" ? tab : "Plain text") === t
                  }
                  className={
                    (draft.format === "html" ? tab : "Plain text") === t
                      ? "active"
                      : ""
                  }
                  onClick={() => setTab(t)}
                >
                  {t}
                </button>
              ))}
            </div>
            <Field
              label={
                draft.format === "html" && tab !== "Plain text"
                  ? `${tab} code`
                  : "Plain-text message"
              }
            >
              <textarea
                className="code-editor"
                spellCheck={false}
                value={
                  draft.format === "html" && tab === "HTML"
                    ? draft.html || ""
                    : draft.format === "html" && tab === "CSS"
                      ? draft.css || ""
                      : draft.body
                }
                onChange={(e) =>
                  patch(
                    draft.format === "html" && tab === "HTML"
                      ? { html: e.target.value }
                      : draft.format === "html" && tab === "CSS"
                        ? { css: e.target.value }
                        : { body: e.target.value },
                  )
                }
              />
            </Field>
            {draft.format === "html" && (
              <div className="style-controls">
                <Field label="Accent color">
                  <input
                    type="color"
                    value={draft.accent || "#dc304c"}
                    onChange={(e) => patch({ accent: e.target.value })}
                  />
                </Field>
                <Field label="Page color">
                  <input
                    type="color"
                    value={draft.background || "#ffffff"}
                    onChange={(e) => patch({ background: e.target.value })}
                  />
                </Field>
                <Field label="Button corners">
                  <input
                    type="range"
                    min="0"
                    max="24"
                    value={draft.radius ?? 6}
                    onChange={(e) => patch({ radius: Number(e.target.value) })}
                  />
                </Field>
              </div>
            )}
            <p>
              Use <code>{"{{first_name}}"}</code> for personalization. Colors
              and corners are available in CSS as <code>var(--accent)</code> and{" "}
              <code>var(--radius)</code>.
            </p>
            <div className="actions">
              <button
                onClick={() =>
                  patch({
                    html:
                      (draft.html || "") +
                      '\n<div class="email-card"><h2>A little more about us</h2><p>Add your content here.</p></div>',
                    format: "html",
                    css: draft.css || starterCss,
                  })
                }
              >
                Add content box
              </button>
              <button
                onClick={() =>
                  download(
                    "echo-template.html",
                    `<!doctype html><html><head><style>${templateCss(draft)}</style></head><body>${draft.html || ""}</body></html>`,
                    "text/html",
                  )
                }
                disabled={draft.format !== "html"}
              >
                Export HTML
              </button>
            </div>
          </section>
          <section className="panel studio-preview">
            <div className="section-heading">
              <h2>Live preview</h2>
              <button aria-pressed={mobile} onClick={() => setMobile(!mobile)}>
                {mobile ? "Mobile · 375 px" : "Desktop"}
              </button>
            </div>
            <p>{draft.subject}</p>
            <div
              className={mobile ? "preview-device mobile" : "preview-device"}
            >
              {draft.format === "html" ? (
                <EmailPreview
                  html={(draft.html || "").replaceAll("{{first_name}}", "Alex")}
                  css={templateCss(draft)}
                />
              ) : (
                <div className="plain-preview">
                  {draft.body.replaceAll("{{first_name}}", "Alex")}
                </div>
              )}
            </div>
            <small>
              Preview is isolated: scripts, forms, navigation, and external
              resources are blocked. Email clients may render CSS differently.
            </small>
          </section>
        </div>
      </>
    );
  return (
    <>
      <Header
        title="Templates studio"
        description="Your messages, your design. Reusable plain-text and HTML emails."
        action={
          <button
            className="primary"
            onClick={() => {
              setError("");
              setTab("HTML");
              setDraft({
                id: uid(),
                name: "",
                subject: "",
                body: "Hi {{first_name}},\n\nLet’s connect.\n\nBest,\nAmmar",
                format: "html",
                html: starter,
                css: starterCss,
              });
            }}
          >
            New template
          </button>
        }
      />
      <section className="panel template-usage">
        <div>
          <h2>Template usage</h2>
          <p>
            Campaigns linked since this update · no engagement data inferred
          </p>
        </div>
        <div className="usage-bars">
          {templates.map((t) => (
            <div key={t.id}>
              <span>{t.name}</span>
              <meter
                min="0"
                max={Math.max(1, campaigns.length)}
                value={uses(t.id)}
              />
              <strong>{uses(t.id)}</strong>
            </div>
          ))}
        </div>
      </section>
      <Field label="Search templates">
        <input
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          placeholder="Find a template…"
        />
      </Field>
      <div className="template-grid">
        {templates
          .filter((t) =>
            (t.name + t.subject).toLowerCase().includes(search.toLowerCase()),
          )
          .map((t) => (
            <section className="panel template-card" key={t.id}>
              <div className="template-preview">
                {t.format === "html" ? (
                  <EmailPreview
                    html={t.html || ""}
                    css={templateCss(t)}
                    title={`Preview ${t.name}`}
                  />
                ) : (
                  <>
                    <h3>{t.subject}</h3>
                    <p>{t.body}</p>
                  </>
                )}
              </div>
              <Badge>{t.format === "html" ? "HTML + CSS" : "Plain text"}</Badge>
              <h2>{t.name}</h2>
              <footer>
                <button
                  onClick={() => {
                    setDraft({ ...t });
                    setError("");
                    setTab("HTML");
                  }}
                >
                  Edit template
                </button>
                <button className="text-button" onClick={() => useTemplate(t)}>
                  Use template →
                </button>
              </footer>
            </section>
          ))}
      </div>
    </>
  );
}

export function templateCss(t: {
  css?: string;
  accent?: string;
  background?: string;
  radius?: number;
}) {
  return `:root {--accent:${t.accent || "#dc304c"};--radius:${t.radius ?? 6}px} body {background:${t.background || "#ffffff"}}\n${t.css || ""}`;
}
