# Local release acceptance — 2026-12-02

## Executed checks

- 26 frontend component/unit tests passed, including the edited-password Save & test regression. Real-browser journeys passed against the disposable API: two-tab conflict/recovery, and CSV/manual import, reload persistence, HTML/CSS templates and sender credential redaction. Browser test assertions wait for confirmed server saves; deliberately overriding the unsaved-changes warning can still discard pending edits.
- 85 Django tests passed on isolated PostgreSQL 17 and Redis 7, including three new full-journey/recovery regressions. No migration drift.
- Complete API journey: encrypted sender creation, connection test (simulated provider boundary), contact import/deduplication, HTML template, authoritative audience/sender review, launch/preparation, pause/resume, SMTP acceptance, scheduled follow-up, matched reply/deduplication, follow-up cancellation, idempotent portal reply, CSV export, unsubscribe and archive.
- Temporary SMTP recipient rejection retries; permanent rejection fails and suppresses. A stale interrupted submission becomes uncertain and is not automatically resubmitted. These are deterministic task tests, not an actual worker process-kill test.
- Real PostgreSQL `pg_dump` and `pg_restore` into a separate disposable database preserved ownership, contacts, correspondence, opt-out and account passwords. The protected credential key decrypted restored mailbox credentials; a wrong key failed. Restored fixture campaigns stayed paused, with no queued mail. This validates the procedure on synthetic data, not an AWS backup service or production recovery objective.
- Real Redis stop/restart: login returned a controlled 503 during outage, then 200 after recovery. An initial test-harness configuration error was corrected; the application throttle settings were left unchanged.
- Real Gunicorn/Nginx/Caddy redaction test passed, including encoded unsubscribe tokens, Referer, and upstream API failure.
- Sender UI now saves and tests without closing/reopening. Test is disabled only while running; form validation still applies. Two obsolete demo-only labels were corrected. Namecheap app-password guidance is in the form.

## Reproduction

```sh
sh scripts/qa_local.sh
sh scripts/qa_recovery.sh
sh scripts/qa_proxy.sh
```

These scripts use disposable uniquely named containers and internal networks, synthetic credentials, no deployment `.env`, and no provider mail. The restore fixture and key are removed with the containers. Recovery is also included in backend CI. For live browser testing, start `sh scripts/qa_browser.sh`, then run `npm run test:e2e:live` in the frontend repository; the fixture API expires after five minutes.

## Provider information required

For each sender, provide the email address, display name, provider/plan, IONOS region if applicable, SMTP host/port/TLS mode, and IMAP host. Echo currently authenticates using the full sender email address for both protocols and one mailbox/application password. IMAP uses TLS port 993. Separate authentication usernames, separate SMTP/IMAP passwords, OAuth-only accounts and aliases requiring a different login are not currently supported.

Enter credentials directly in Echo's Sender Accounts form; do not paste them into chat, source files or Git. No provider billing/master-account password, API token or MX change is required.

| Provider | SMTP | IMAP | Credential |
|---|---|---|---|
| Namecheap Private Email | `mail.privateemail.com`, 465 TLS or 587 STARTTLS | `mail.privateemail.com`, 993 TLS | Full email address + application password |
| IONOS Mail Basic/Business, .com settings | `smtp.ionos.com`, 465 TLS or 587 STARTTLS | `imap.ionos.com`, 993 TLS | Full email address + mailbox password |

Namecheap: enable SMTP and IMAP in **Settings → Connect third-party apps**. Create an Echo-specific password under **Settings → Launch Security Center → App passwords**. Current Namecheap documentation distinguishes this from the webmail master password. [Configuration](https://www.namecheap.com/support/knowledgebase/article.aspx/1179/2175/general-private-email-configuration-for-mail-clients-and-mobile-devices/) · [Application password guide](https://www.namecheap.com/support/knowledgebase/article.aspx/10816/2178/how-to-use-app-passwords-for-private-email/).

IONOS: confirm account country/region and product. The table applies to published .com Mail Basic/Business settings; Exchange/Microsoft 365 accounts can require different setup. [IONOS settings](https://www.ionos.com/help/email/general-topics/ionos-mail-server-details-for-imap-pop3-and-smtp/).

Also needed: two controlled recipient inboxes for acceptance testing, permission to send a small identified test campaign to them, and each provider's applicable mailbox/domain sending limits. Limits depend on plan/account and other senders sharing it; Echo's configured caps do not override provider restrictions. [Namecheap limits](https://www.namecheap.com/support/knowledgebase/article.aspx/10719/2179/email-sending-and-usage-limits-for-private-email/).

The acceptance test will verify receipt, plain/HTML rendering, headers/signature, reply matching, portal response, stop-on-reply, unsubscribe, and a controlled rejection. Bounces/delivery reports depend on provider evidence. SMTP acceptance is never presented as guaranteed inbox delivery. IMAP polls INBOX read-only; rules moving replies elsewhere can prevent matching and must be considered during setup.

## Remaining deployment gates

Actual HTTPS domains and routing, trusted proxy/cookie/CSRF behavior, AWS secrets/IAM/network/egress controls, persistent off-host backups and key custody, cloud log retention/redaction, monitoring/alert delivery, actual provider acceptance, and representative concurrent load on the intended host remain deployment-specific. MX records remain unchanged. Verify existing SPF/DKIM/DMARC against provider guidance without silently changing DNS.

The core product is real; only test fixtures simulate mail. Tests do not establish every possible failure interleaving, universal deliverability, full accessibility certification, or production capacity.
