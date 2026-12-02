# SEC-005: unsubscribe token logging

The backend uses `config.gunicorn_logging.SafeLogger` for both Gunicorn log streams and a redacting Django console formatter. Rendering is redacted after message interpolation and traceback formatting. Request paths retain `/api/unsubscribe/[redacted]/`; query strings and Referer values are omitted from Gunicorn access logs. Encoded path variants are covered without decoding control bytes into forged log lines.

Nginx uses a fixed route classification, generated request ID, method, status and duration. It does not record request URLs, queries or headers. Nginx cannot filter raw error lines, so server-level error output is disabled: diagnose HTTP failures with safe access logs and redacted backend errors. Startup/configuration validation remains available through `nginx -t` and container startup output. This is an intentional diagnostic tradeoff.

Caddy masks request URIs and removes request/response headers at both access and default runtime log encoders. Runtime message paths are also redacted. Configuration was checked with `caddy validate` and follows the official [Caddy log filters](https://caddyserver.com/docs/caddyfile/directives/log). The app and proxies set `Referrer-Policy: no-referrer`.

## Verification

- Unit tests: literal, percent-encoded and double-encoded paths; Referer text; exception tracebacks; preservation of ordinary outbound IDs; encoded log-line injection.
- Isolated real containers: synthetic unknown tokens return 404 through Gunicorn, Nginx and Caddy; tokens absent from all three logs, including forced upstream failures.
- Regression suite run against local PostgreSQL; no real emails sent. Existing uncommitted changes from other work were not staged with this fix.

To repeat the container check from the combined local workspace, build `echo-api` and `echo-web` with Compose, then run `sh deploy/check_log_privacy.sh` in WSL/Linux. It requires the local `echo_default` database network and `.env`; it creates and removes its own network/containers, publishes no ports and performs read-only requests. Never run it against production credentials.

## Deployment boundary

This fixes repository-controlled logging. AWS load balancer, CloudWatch, WAF, Vercel request logs, APM and any external log collectors still require configuration and a synthetic-token inspection in the actual deployment. Do not enable raw URL/header/body tracing on this endpoint. Restrict log access and define retention with the deployment owner. Historical logs are not deleted or rewritten by this patch, and existing unsubscribe tokens are not rotated.

SEC-001 through SEC-004 already have code fixes; real trusted-proxy throttling and live-provider acceptance remain separate deployment gates. This document does not mark uninspected cloud sinks as verified.
