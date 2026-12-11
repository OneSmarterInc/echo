# Echo external API v1

Base URL: https://YOUR-ECHO-HOST/api/v1/
API reference: /api/v1/docs/; field contracts: /api/v1/schema/.
These references are public and contain no account data.

## Authentication and ownership

Create a key in the signed-in portal API keys page. Select an account, scopes and expiry (maximum one year). Copy the secret immediately; it cannot be retrieved again. Send it only to your Echo HTTPS endpoint as Authorization: Bearer $ECHO_API_KEY. Keep it in a server-side secret store, never in a frontend bundle. Revocation is immediate for subsequent requests. Account creation, account administration and key administration are session-only and never accessible to bearer keys.

Every resource is restricted to the key's account, including keys owned by administrators. Assigned shared senders may be used, but only the mailbox creator may change, test or disable SMTP configuration through this API. Legacy shared mailbox management stays in the administrator portal. All created resources include ownerId, ownerName, createdVia, apiKeyId and apiKeyName. Resource origin remains unchanged when another key edits it.

All writes require Idempotency-Key: a new 8-128 character printable ASCII token for each logical operation. Retry the same operation with exactly the same body, URL and token. Replays return the saved result; changing the payload returns 409. Use a new token after correcting a validation error or deliberately retrying a failed connection test. Keys are serialized during writes so simultaneous duplicate requests cannot double launch or send a test. Responses and request hashes are retained for replay; SMTP passwords are encrypted, never returned or logged. Credential deletion and key retirement must follow your retention policy.

Limits: 120 requests/minute/key; connection and campaign tests share 10/hour/account. A 429 response includes retry timing. Reads support page=1 and pageSize=25|50|100. Lists return items, total, page and pageSize. Most lists support search. Errors use normal HTTP 400 validation, 401 invalid key, 403 scope/access, 404 unavailable resource, 409 idempotency conflict and 429 throttling.

## Recommended workflow

1. Create or select an assigned sender; test a newly created sender connection.
2. Create a reusable template and optionally a recipient group, or supply recipients directly with each campaign.
3. Create a draft campaign with senderIds, recipients/groupIds, steps and sending schedule.
4. Preview/render and queue a test. Poll its batch ID until completed; provider acceptance is not proof of inbox delivery.
5. Launch explicitly. Poll campaign status/messages, replies and bounce reports.
6. Pause before editing an already launched sequence/schedule. Resume after validation. Editing preserves sent history; it does not resend historical steps or clear recipient holds.

## Core endpoints

GET/POST /senders/, /groups/, /templates/, /campaigns/
GET/PATCH/DELETE /senders/{id}/, /groups/{id}/, /templates/{id}/, /campaigns/{id}/
GET/POST /groups/{id}/contacts/ (POST upserts by email; does not replace the list)
POST /senders/{id}/test/ {}
POST /campaigns/{id}/actions/launch|pause|resume|archive|restore/ {}
GET /campaigns/{id}/status/
GET /campaigns/{id}/messages/?status=accepted&page=1&pageSize=25
POST /campaigns/{id}/tests/ {"emails":["your-test@example.com"],"senderId":"SENDER_UUID","stepIndex":0}
GET /tests/{batchId}/

Scope names match resource verbs: senders:read/write/test, groups:read/write, templates:read/write, campaigns:read/write/send/test. Launch/resume require campaigns:send; pause/archive require campaigns:write. Tests require campaigns:test, polling requires campaigns:read.

DELETE sender disables it instead of deleting history. DELETE campaign archives and soft-deletes it, cancels pending sends, and refuses deletion during sending. DELETE group/template removes the reusable object. Campaign historical recipient snapshots are retained.

## Sender body

POST /senders/
{
  "name":"Customer SMTP", "email":"sender@example.com",
  "host":"smtp.example.com", "port":587, "imap":"imap.example.com",
  "password":"READ_FROM_YOUR_SECRET_STORE", "provider":"Custom",
  "limit":100, "hourlyLimit":6, "minInterval":600,
  "fromEmail":"sales@example.com", "fromName":"Pete Hager",
  "replyTo":"care@example.com", "signatureHtml":"", "signatureCss":""
}

name/email/host/imap/password are required for creation. SMTP supports TLS 465 or STARTTLS 587. The configured shared credential authenticates SMTP and IMAP; separate IMAP passwords are not supported. Administrators must first approve both hosts in MAIL_HOST_ALLOWLIST. Private/network-internal targets remain blocked. Creation and credential changes reset connection status; clients cannot mark a sender Ready. POST test checks SMTP and IMAP synchronously with existing bounded network timeouts and changes status. It sends no email. Do not retry a timed-out request with a different idempotency token until checking its status.

PATCH sender accepts the same mutable fields, plus status Paused/Not connected. Password omission retains the current secret. The response never includes the password.

## Groups and templates

POST /groups/
{"name":"December audience","description":"Consent-reviewed recipients","columns":["department"],"contacts":[{"email":"recipient@example.com","name":"Alex","company":"Example","attributes":{"department":"IT"}}]}

POST /templates/
{"name":"Introduction","subject":"Hello {{name}}","body":"Hello {{name}}, ...","format":"text"}

HTML templates use format html plus html/css and a plain-text body. Use the portal's supported personalization fields. Contact attributes are bounded strings with lowercase identifier names. Group and inline campaign audiences are limited to 50,000 contacts per request/group. Do not upload secrets into contact attributes.

## Campaign body

POST /campaigns/
{
  "name":"December outreach",
  "senderIds":["SENDER_UUID"],
  "recipients":[{"email":"recipient@example.com","name":"Alex","company":"Example"}],
  "steps":[
    {"subject":"Hello {{name}}","body":"Our introduction","format":"text","delay":0},
    {"subject":"Following up","body":"Our follow-up","format":"text","delay":3}
  ],
  "timezone":"America/New_York", "windowStart":"09:00", "windowEnd":"17:00",
  "weekdays":true, "interval":600, "start":""
}

Use groupIds instead of recipients for a reusable owned audience. Inline recipients create an account-owned group. Each step can reference an owned templateId; missing text/design fields are filled from that template, and explicit values override it. Steps are zero-indexed; delay is in days. At most 20 steps, with optional sendCount (1-10), repeatDelay (1-90) and disabled for follow-ups. The first step cannot be disabled. To remove a follow-up on a launched paused campaign, mark it disabled rather than shifting historical step indexes.

PATCH accepts the same configuration fields; use status actions instead of changing status directly. Sending options also include sendingDays (Monday=0), timeBlocks [{day,start,end}], fromNames/fromEmails maps keyed by sender UUID, autoSpacing, stepDailyLimit, randomizeInterval and intervalMax. See machine-readable field contracts for exact types/limits. From addresses must be authorized mailbox identities. start is an ISO date/time; timezone controls the send window. No automatic send occurs merely from creating the draft.

## Tests, status and interpretation

Campaign test POST accepts 1-5 email addresses, optional senderId (must belong to campaign), and optional active stepIndex. Omit stepIndex to test all active steps. It returns 202 and a durable batch ID; the worker sends it asynchronously. Tests do not enroll recipients or advance the real sequence. Suppressed test addresses are rejected. Poll /tests/{id}/ for delivery/error state.

Campaign status returns per-state send counts, delivery outcomes, accepted, bounceReported and estimatedDelivered. SMTP acceptance is not an inbox-placement guarantee; images loaded may include automated fetches. Messages exposes each outbound recipient, step, status, delivery, dueAt, sentAt, messageId, error and retained bounceEvidence. Do not interpret missing diagnostics as a confirmed cause.

## Operational coverage

See the operational endpoint section below for inbox replies, delivery queue, bounce recovery, recipient exports and preview contracts. No endpoint allows account creation, role changes, unrestricted sender assignment or disabling global unsubscribe protection.

## Example request

curl --fail-with-body -X POST "$ECHO_URL/api/v1/campaigns/" \
  -H "Authorization: Bearer $ECHO_API_KEY" \
  -H "Idempotency-Key: campaign-create-unique-001" \
  -H "Content-Type: application/json" --data-binary @campaign.json

After creation, save the returned id; call its tests endpoint and then its actions/launch/ endpoint with separate idempotency tokens. Keep campaign, batch and message IDs in integration logs; never log Authorization headers or SMTP credentials.

## Extended operations

All routes below use `/api/v1/`. Pagination uses `page` (starting at 1) and `pageSize` (25, 50, or 100). Every mutating operation requires `Idempotency-Key`; repeated identical requests return the previous result. Render and audience previews are read-only POSTs and do not require that header. Every lookup is restricted to the key account, including administrator-owned keys.

| Method and path | Scope | Input / output |
| --- | --- | --- |
| GET `dashboard/?source=api` | `dashboard:read` | `source` accepts `api`, `portal`, `all`; returns campaign, message and delivery counts |
| GET `inbox/?search=alice` | `inbox:read` | Paged conversations, email/name, campaign/sender IDs, unread/archive flags |
| GET `inbox/{id}/` | `inbox:read` | Paged incoming/outgoing message bodies, direction, time and status |
| PATCH `inbox/{id}/` | `inbox:write` | `{ "unread": false, "archived": true }`; applies flags to matched incoming messages |
| POST `inbox/{id}/replies/` | `inbox:send` | `{ "body": "Thanks for your reply." }`; queues one reply, returns 202 and outbound ID |
| GET `queue/?status=uncertain` | `queue:read` | Paged pending/failed/uncertain messages; optional `campaignId`, `search`, `status` |
| POST `queue/{id}/resolve/` | `queue:write` | `{ "outcome": "sent", "sentAt": "2026-12-11T10:00:00Z", "note": "Provider confirmed acceptance" }`, or `outcome: "not_sent"` with note to retry |
| GET `bounces/` | `bounces:read` | Paged reports with evidence and explanation; optional campaignId/search |
| GET `bounces/{id}/` | `bounces:read` | Detailed evidence, explanation, recipient hold, review and recovery status |
| POST `bounces/{id}/review/` | `bounces:write` | Records review only; never removes a hold or resends |
| POST `bounces/{id}/recover/` | `bounces:write` | Queues recovery from a still-assigned sender inbox; returns 202 |
| POST `bounces/recover-all/` | `bounces:write` | Queues missing reports across this account; worker processes the durable queue |
| GET `suppressions/` | `suppressions:read` | Own account blocks and global blocks matching own known recipients; scope identifies each |
| POST `suppressions/` | `suppressions:write` | `{ "email": "recipient@example.com", "reason": "Manual block" }`; blocks only this account |
| DELETE `suppressions/` | `suppressions:write` | `{ "email": "recipient@example.com", "reason": "Correction confirmed" }`; removes only own manual block |
| POST `email/render/` | `templates:read` | `{ "html": "<p>Hello</p>", "css": "p { color: #222; }" }`; returns sanitized/inlined HTML, no sending |
| POST `audience/preview/` | `campaigns:read` | `{ "groupIds": ["uuid"], "senderIds": ["uuid"] }`; eligible/duplicate/suppressed counts and bounded sample |
| GET `campaigns/{id}/recipients/` | `campaigns:read` | Paged enrolled recipients, sender IDs, held flag and attributes; optional search |
| GET `campaigns/{id}/recipients/export/` | `campaigns:read` | Streamed CSV export (1,000-row DB chunks), formula-injection-safe cells |
| PATCH `groups/{id}/contacts/{contactId}/` | `groups:write` | Partial email/name/company/attributes update; group revision advances |
| DELETE `groups/{id}/contacts/{contactId}/` | `groups:write` | Removes a contact from this group's future audience, not existing enrollments |

Replies require a matched incoming message and an assigned ready sender. Suppressed recipients cannot receive replies or retries. Uncertain-message resolution requires provider evidence; claiming `sent` records acceptance, while `not_sent` may queue another submission. Do not use it to guess delivery outcomes. Recovery reads matching bounce reports without sending mail. Global unsubscribe protection is never removable through integration keys. Removing an account manual suppression does not reactivate held recipients or cancelled messages.

Restore returns archived campaigns to Paused (or Draft if never launched), without sending. Deleted campaigns remain unavailable. Resume accepts an optional {"start":"ISO_DATE_TIME"} for future scheduled sending. Follow-up removal uses PATCH steps with disabled:true, preserving historical step indexes. Restarting already sent messages is intentionally not a retry operation: create a new campaign with a new idempotency token after reviewing consent and suppression.

`GET /api/v1/groups/{id}/export/` requires `groups:read` and streams the owned group as CSV with the same formula protection and 1,000-row database chunks as campaign exports. Dashboard responses also include `imagesLoaded`, `readReceipts`, `replies`, and 24 hourly acceptance buckets for the preceding 24 hours, with explicit `trendSince` and `trendTimezone`. Image loads can include automated activity. API-initiated replies, retry resolutions and bounce recovery retain account/mailbox access checks in asynchronous workers.


## Download and prerequisites

Download this guide from **Portal → API Keys → Download API documentation (.md)**, or `GET /api/v1/docs/download/`. The download contains documentation only; it never embeds an issued key, account details or SMTP passwords.

Before integrating, obtain an existing Echo account and a key issued for that account. Choose only the required permissions. Store the key as `ECHO_API_KEY` in your server environment, and set `ECHO_URL` to your deployment origin (for example `https://backend.echo.onesmarter.com`, without `/api/v1`). Have an approved SMTP/IMAP server, valid mailbox credentials, and a test mailbox you control. The operator must configure the server host allowlist and run the Echo worker and scheduler.

Use the API for campaigns, sending and reporting. Account creation, account administration, API-key issuance, revocation and mailbox assignment are portal operations. An API key belonging to an administrator still sees only its owner's resources. The key does not grant access to other accounts.

## Python quick start

This runnable Python 3.12+ example uses only the standard library. It assumes you have already created and tested a sender using the sender endpoints above. Set `ECHO_SENDER_ID` to that sender ID and `ECHO_TEST_RECIPIENT` to a mailbox you control. It creates a **draft** campaign and queues a real test email, but does **not** launch the campaign to its audience. Run it only when you intend to send that test.

```python
import json
import os
import time
import uuid
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

BASE = os.environ['ECHO_URL'].rstrip('/') + '/api/v1/'
KEY = os.environ['ECHO_API_KEY']
SENDER = os.environ['ECHO_SENDER_ID']
TEST_RECIPIENT = os.environ['ECHO_TEST_RECIPIENT']


def call(method, path, data=None, operation_id=None):
    headers = {'Authorization': f'Bearer {KEY}', 'Accept': 'application/json'}
    body = None
    if data is not None:
        headers['Content-Type'] = 'application/json'
        body = json.dumps(data).encode('utf-8')
    if operation_id:
        headers['Idempotency-Key'] = operation_id
    request = Request(BASE + path, data=body, headers=headers, method=method)
    try:
        with urlopen(request, timeout=60) as response:
            return json.load(response)
    except HTTPError as error:
        detail = error.read().decode('utf-8', errors='replace')
        raise RuntimeError(f'Echo HTTP {error.code}: {detail}') from error
    except URLError as error:
        raise RuntimeError(
            'Request failed before a response. Save the operation ID and retry '
            'with exactly the same request; do not generate a new ID blindly.'
        ) from error


# Persist these operation IDs and returned resource IDs in your integration.
create_id = str(uuid.uuid4())
campaign = call('POST', 'campaigns/', {
    'name': 'Integration test campaign',
    'senderIds': [SENDER],
    'recipients': [{'email': TEST_RECIPIENT, 'name': 'Test recipient'}],
    'steps': [
        {'subject': 'Integration test', 'body': 'This is the first email.', 'delay': 0},
        {'subject': 'Follow-up', 'body': 'This is the follow-up.', 'delay': 3},
    ],
    'timezone': 'America/New_York',
    'windowStart': '09:00', 'windowEnd': '17:00',
    'weekdays': True, 'interval': 600, 'start': '',
}, create_id)
campaign_id = campaign['id']
print('Draft campaign:', campaign_id)

test_id = str(uuid.uuid4())
batch = call('POST', f'campaigns/{campaign_id}/tests/', {
    'emails': [TEST_RECIPIENT], 'stepIndex': 0,
}, test_id)
print('Test batch:', batch['id'])

for _ in range(60):
    result = call('GET', f"tests/{batch['id']}/")
    print('Test status:', result['status'])
    if result['status'] in {'complete', 'failed', 'uncertain'}:
        break
    time.sleep(5)
else:
    raise RuntimeError('Test still pending. Check the worker; keep polling this batch ID.')

if result['status'] != 'complete':
    raise RuntimeError('Inspect the test result before sending another test.')
print('Test accepted. Check the recipient inbox and spam folder before launch.')
print(call('GET', f'campaigns/{campaign_id}/status/'))
```

After reviewing the test, launch explicitly with a new operation ID:

```python
launch_id = str(uuid.uuid4())
result = call('POST', f'campaigns/{campaign_id}/actions/launch/', {}, launch_id)
```

`complete` means the test batch was submitted successfully; it does not prove inbox placement. Testing a draft does not send its production sequence. Omit `stepIndex` to test all active sequence steps, or choose `1` for the first follow-up.

## Editing follow-ups and checking progress

1. `POST campaigns/{id}/actions/pause/` with `{}` and a new operation ID.
2. `GET campaigns/{id}/` to read the latest saved sequence.
3. `PATCH campaigns/{id}/` with the updated complete `steps` array and a new operation ID. Preserve step indexes. Mark a sent sequence's follow-up `disabled: true` to remove future sends safely.
4. Test the changed step using `POST campaigns/{id}/tests/`.
5. `POST campaigns/{id}/actions/resume/` with `{}` or a future `start` timestamp.
6. Poll `campaigns/{id}/status/`, `campaigns/{id}/messages/` and `queue/`. Page through all results; the default list page does not contain every recipient.

A resumed sequence continues existing recipient progress; it does not resend already accepted steps. Sending remains subject to the campaign time zone, active days/windows, configured daily/hourly capacity, mailbox spacing, recipient holds and suppression. Creating a campaign or changing a schedule does not bypass these rules.

Use `inbox/` to retrieve matched replies, and `inbox/{id}/replies/` to queue a response. Use `bounces/` to inspect the provider evidence and explanation for each bounce; `recover-all` recovers missing evidence without resending messages. Review does not remove recipient holds. Fix permanent recipient errors by correcting future recipient lists after confirming the address, not by repeatedly retrying rejected mail.

## Error handling and troubleshooting

| Result | Meaning and next action |
| --- | --- |
| `400` | Read the returned field errors; correct input. Sender connection failures also return 400. |
| `401` | Missing, invalid, expired or revoked key. Obtain a valid key through the portal. |
| `403` | Required scope or resource access is missing. Ask the account administrator to grant the necessary permission. |
| `404` | Resource does not exist or is outside this key's account. Verify IDs and account ownership. |
| `409` | The operation ID was reused for different content, or a state conflict prevents the action. Re-read state; never silently replay a different send under the same token. |
| `429` | Rate limit reached. Honor `Retry-After`; avoid rapid polling. |
| Network timeout / `5xx` | The outcome may be unknown. Retry with the original idempotency token and exact request. Check existing campaign/test/message IDs before initiating another send. |
| Test remains queued | Verify the worker and scheduler are running and inspect the batch status. Do not create duplicate test batches. |
| Campaign sends nothing | Check campaign status, start time, time zone, window/day, ready assigned senders, available capacity, preparation status, recipient holds and suppressions. |
| Accepted but not received | Search recipient spam/all-mail and obtain provider delivery evidence. Acceptance is not inbox placement. |
| Bounce reason missing | Queue recovery, then poll the bounce record. If the original report contains no useful evidence, request a provider trace using its Message-ID. |

Keep API keys and SMTP credentials out of URLs, source control, browser storage and logs. Use HTTPS. Log operation/resource IDs and sanitized error categories. Rotate by issuing a new key, switching the integration, verifying requests, then revoking the old key. Revocation prevents subsequent API requests; it does not automatically cancel previously scheduled campaigns. Pause those campaigns explicitly when required.


## SMTP sender identity defaults

The SMTP setup form and `POST/PATCH /api/v1/senders/` support these optional fields:

| Field | Meaning | Blank value |
| --- | --- | --- |
| `fromName` | Recipient-visible display name, up to 200 characters | Uses the sender record's `name` |
| `fromEmail` | Default send-as/From email address, on the authenticated mailbox's domain | Uses mailbox `email` |
| `replyTo` | Explicit Reply-To address; may use another domain | For a send-as alias, replies route to the connected mailbox; otherwise normal From-address reply behavior |

The existing `name` is the sender record label; `email` remains the SMTP/IMAP login and SMTP envelope sender. These identity settings do not replace authentication credentials. A provider must authorize a send-as alias; Echo's same-domain validation is not proof of provider authorization. Line breaks/control characters and invalid addresses are rejected. Changing the mailbox domain also revalidates its saved send-as address.

Campaign `fromNames` and `fromEmails` override sender defaults. Normal campaign mail, follow-ups, replies and test sends use the same identity/header construction. New campaign enrollment snapshots retain their chosen From identity. Reply-To is read from the sender configuration at send time. An external reply-to inbox must forward replies into the connected mailbox if you want Echo's IMAP reply tracking and stop-on-reply handling to see them.

Omitting any of these fields in PATCH preserves it; send an empty string to clear the default. SMTP host, TLS/STARTTLS port, IMAP host, password, signature and sending limits continue using the existing documented fields. This release does not enable unauthenticated SMTP, arbitrary envelope spoofing or separate SMTP/IMAP credentials.
