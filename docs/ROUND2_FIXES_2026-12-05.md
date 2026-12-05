# Round-two fixes — 2026-12-05

## REL-201

SMTP sender refusal remains a mailbox fault that retains queued work. DATA errors are bounded at three attempts, including 4xx temporary responses; a final failure stops the enrollment, cancels queued campaign work and retains only SMTP/enhanced codes. DATA rejection alone neither trips the mailbox breaker nor globally suppresses the recipient. General SMTP response errors also have a three-attempt limit; connection/authentication/uncertain-send recovery retain their separate policies. See SMTP_RECOVERY.md.

Tests simulate six dispatch calls for 552 5.3.4, 554 5.7.1 and 451 4.3.0: only three SMTP attempts occur, with the first two queued and the third failed. Real provider classification remains an acceptance task.

## PERF-201

Next-window lookup jumps between local dates and blocks. Only daylight-saving offset-transition dates use a bounded UTC-minute fallback, preserving skipped/duplicate-clock behavior. Queue responses cache by campaign and available timestamp within one request. No cross-request cache or stale configuration persistence is introduced.

Measured locally: 50 uncached far-window lookups took **0.0010 seconds**, below the requested 0.2-second check. This is a calculation benchmark, not an end-to-end production latency promise. A separate test verifies 50 identical queue timing inputs call the calculation once. Existing and added spring/fall tests pass.

## UX-201

A shared formatter turns DRF string/list/nested-field errors into readable messages, preserves status codes and field-path metadata in ApiError, and avoids exposing JSON transport paths in the main message. Callers use Error.message through errorMessage. Password settings and synchronous sender form errors mark affected controls with aria-invalid and an associated message; pending workspace autosave errors continue to appear in the persistent recovery banner. Root-level error arrays are processed before the success-response shape guard.

## SEC-201

Vercel and local Nginx now share a strict application CSP, anti-framing, nosniff, no-referrer and HSTS headers. Nginx repeats the shared include in locations with their own add_header directives so inheritance does not drop it. Inline styles and data fonts/images remain allowed for current templates and bundled fonts; inline scripts, third-party scripts and objects remain blocked. HSTS only takes effect on HTTPS responses; local HTTP is not a production HTTPS check.

Production-build Chromium check verifies policy response headers, blocked inline script execution, sandboxed preview text/CSS, export download initiation and generated inert HTML. The OS download-completion wait stalled on Windows; final disk saving is not claimed. The existing export-isolation test separately verifies exported markup cannot execute scripts or fetch external resources.

No guessed /api rewrite was added to Vercel: deployment API routing and direct-origin CORS/cookie design remain open as recorded in RELEASE_GATES_2026-12-05.md. CSP connect-src currently permits same-origin only; an approved direct AWS API origin must be explicitly added when that design is implemented. Deployed-origin header verification remains pending.

References: https://vercel.com/docs/project-configuration/vercel-json#headers and https://developer.mozilla.org/en-US/docs/Web/HTTP/Reference/Headers/Content-Security-Policy/frame-src .

## FE-203

Repaired all five damaged punctuation sequences in model.ts, including the duplicated campaign name. A source-file regression rejects the known double-encoding markers.

## Verification

Backend: **177 tests passed**, migration drift clean, Ruff lint and required formatter checks pass. Frontend: **50 unit tests**, **9 contract browser tests**, and **1 production-build CSP/preview/export test** passed. Build, lint and format checks passed. Tests use synthetic transports and isolated databases; no real provider test message was sent. No push or production deployment is included in this change.

Local runtime updated and healthy. HTTP inspection confirmed CSP and frame protection on the application document, plus CSP on static assets. Vercel deployment headers and real SMTP provider behavior remain unverified. The local changes are not committed or pushed.
