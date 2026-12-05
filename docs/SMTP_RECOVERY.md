# SMTP recovery policy

- Authentication failure: keep the message queued, restore its pre-attempt retry count/timestamp, remove only this attempt's quota reservation, and mark the mailbox Not connected. Successful SMTP and IMAP connection testing enables the mailbox again. Historical attempt reservations remain intact.
- Permanent MAIL FROM refusal: keep the message queued and pause the mailbox immediately. No recipient suppression is created.
- DATA rejection (4xx or 5xx): retry with the existing backoff, then fail at attempt three, stop the enrollment and cancel its queued campaign work. A DATA rejection does not increment the mailbox breaker or create a global suppression. This bounds size/content rejection loops; operators must inspect the stored SMTP/enhanced code to distinguish provider policy from invalid content.
- Other SMTP response failures: retry at most three times, then fail and stop the enrollment. These non-DATA transport failures still increment the mailbox breaker. Sender-stage refusal retains its separate queued/mailbox recovery behavior.
- Connection failures before submission: retain queued work and back off by 10/20/30 minutes. Three consecutive mailbox transport failures pause the mailbox. The persisted counter survives worker restarts and resets after successful submission, recipient-stage response, or a successful connection test. Spacing and rolling quotas still apply.
- A lost connection after submission remains uncertain and is never automatically retried, even after reconnection. This favors avoiding duplicate mail over automatic recovery of ambiguous outcomes.
- Permanent RCPT TO refusal: fail that message and stop its enrollment. Only an explicit enhanced 5.1.x address failure creates a global suppression. Policy (5.7.x), mailbox capacity (5.2.x), and absent enhanced codes do not globally block an address. SMTP and enhanced codes are retained in the message error; raw provider text is not stored.
- The admin operations report includes blocked mailbox count and a bounded list with status, error, and failure counter. Sender-management and queue errors remain visible through existing projections.
- Migration 0008 adds the failure counter. Apply migrations before restarting the worker. No historical failed messages or suppressions are automatically changed; their original classification may be ambiguous.

## Acceptance still required

Controlled IONOS and Namecheap Private Email testing must capture actual MAIL FROM, RCPT TO, and DATA response codes, without passwords or message content. Confirm reconnect/resume behavior and operator visibility. Unit tests simulate these responses; they do not establish provider-specific behavior. Existing incorrectly suppressed addresses need a separate reviewed removal flow (PROD-104).
