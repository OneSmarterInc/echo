# P1 release checklist — 2026-12-05

## P1-001 CI

Ruff is pinned to 0.17.6. Formatting runs after backend tests and deployment checks and still runs after earlier failures unless the job was cancelled. A format failure remains a job failure, but no longer hides test output. Local checks are not evidence of a green hosted run. Push/merge and inspect the backend job and its printed test count before marking hosted acceptance complete.

## P1-002 proxy trust

`ECHO_TRUSTED_PROXIES` is a comma-separated CIDR list, empty by default. Invalid CIDRs fail startup. Only if REMOTE_ADDR belongs to that list does Echo consider the last (rightmost) X-Forwarded-For address. Missing, malformed, port-bearing, or scoped forwarded addresses fall back to REMOTE_ADDR. The first entry is never trusted. Direct/untrusted callers cannot change their budget by forging the header.

The Compose network defaults to 172.29.52.0/24 (`ECHO_NETWORK_SUBNET`). `.env.example` shows the matching trusted CIDR for the controlled Compose deployment; the actual environment was not modified. Initially deploy with `ECHO_TRUSTED_PROXIES` empty, then configure **one entry for each proxy hop you control**, restart the API, and verify the derived address on the target host. Never include public-client networks or 0.0.0.0/0. Do not expose the API directly on an untrusted shared network. Changing a live Docker subnet requires planned network recreation; do not blindly apply this change to an occupied subnet.

This is a rightmost-entry policy, not a chain-walking algorithm. Caddy-to-API and local nginx-to-API single-hop layouts append/emit the relevant peer address. If AWS/Vercel introduces additional proxies, the final entry may identify another proxy rather than the user. Verify/sanitize the final proxy's forwarding contract before enabling trust; listing hops alone does not make the rightmost address the end user. Unsetting the variable restores peer-only behavior.

The per-peer atomic budget counts every attempt. The account budget reserves atomically before authentication and clears its bucket after successful authentication, leaving failed attempts counted and preserving the peer budget. Existing lockouts are not bypassed by supplying a correct password after the account budget is exhausted. Redis failures remain fail-closed.

## P1-003 owner-approved opt-out

Owner decision: restore campaign opt-out. The owner explicitly requested a small visible **Unsubscribe.** link only at the bottom of email. This replaces the earlier remove-footer decision. Campaign messages now carry List-Unsubscribe and List-Unsubscribe-Post, a plain-text URL, and a small HTML link. Portal replies carry neither. Links are generated at message-build time, so already queued campaign messages use the new behavior after deployment.

Production PUBLIC_URL must be a public HTTPS backend origin. Development can use HTTP localhost, which external recipient apps cannot reach. Tokens are bearer capabilities and continue to be redacted in logs. GET only shows the confirmation page; POST creates/updates suppression, stops enrollment, and cancels queued work atomically. Provider one-click POST requires no cookies, session, or CSRF token. Existing links remain functional independently of future message templates.

Still required: public HTTPS reachability and a controlled Gmail/Outlook test of the footer and provider-native unsubscribe control, followed by checking suppression. Header presence alone does not prove a mailbox app will display its native control. No real campaign or provider test message was sent during local regression testing. Optional unsubscribe reasons and the dedicated unsubscribe listing remain separate pending UI/data work.
