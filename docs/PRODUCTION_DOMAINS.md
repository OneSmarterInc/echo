# Echo production domains

- Frontend: https://echo.onesmarter.com (Vercel, OneSmarterInc/echo_frontend).
- Backend: https://backend.echo.onesmarter.com (AWS, OneSmarterInc/echo).
- Requests travel directly from the browser to AWS Caddy, then private Gunicorn. No Vercel API rewrite or additional proxy is assumed.

## Backend environment

Copy `.env.example` to `.env` at the backend repository root. `python deploy/generate_env.py` can generate secrets for a **new installation** and refuses to overwrite an existing file. When moving existing data, retain DJANGO_SECRET_KEY, ECHO_CREDENTIAL_KEY and the database credentials; do not generate replacement encryption keys. The template already sets the two production domains. Never commit the populated file.

`PUBLIC_URL` and `ECHO_TRACKING_PUBLIC_URL` point to the backend for unsubscribe and tracking links. `ALLOWED_HOSTS` contains backend.echo.onesmarter.com. CORS and CSRF allow only https://echo.onesmarter.com. Session cookies remain host-only, Secure, HttpOnly and SameSite=Lax in production. These two HTTPS subdomains are same-site; there is no need for a shared parent-domain cookie or SameSite=None. CSRF tokens are returned by /api/session/ and sent in X-CSRFToken.

The Compose subnet and ECHO_TRUSTED_PROXIES must match. Only Caddy is public; API, database and Redis have no published production ports. If an ALB or CloudFront is introduced before Caddy, review proxy trust before enabling it. Do not blindly add public proxy address ranges.

## DNS and hosting

1. Add echo.onesmarter.com as a custom domain to the Vercel frontend project. Apply the DNS record Vercel displays for that project; do not guess its CNAME target. The committed Vercel build command sets VITE_API_ORIGIN to the backend HTTPS origin.
2. Point backend.echo.onesmarter.com at the AWS server's reserved public IP (A record; AAAA only if IPv6 is configured). Allow inbound TCP 80 and 443 for Caddy; restrict administration access. Caddy obtains and renews the certificate after DNS resolves.
3. On AWS, populate `.env`, run `docker compose up -d --build`, and verify migrations and health checks. Configure the documented monitoring and encrypted off-host backup services separately.
4. Keep MX records unchanged. These web domains do not change IONOS or Namecheap mailbox routing.

## Acceptance checks

- Open the frontend HTTPS address; verify login, refresh, logout, a saved draft, and CSV export. API requests must target the backend, with no CORS/CSRF errors.
- Inspect the session cookie on the backend: Secure, HttpOnly, SameSite=Lax, no Domain attribute.
- A preflight from https://echo.onesmarter.com returns that exact Access-Control-Allow-Origin, Access-Control-Allow-Credentials:true, Vary:Origin and the Echo custom headers. An unrelated origin receives no CORS grant.
- Verify actual client identity at Caddy/Django for login throttling.
- Verify a controlled recipient can use the public unsubscribe link and image URL. A tracking image load does not prove human reading or inbox delivery.

DNS records, AWS deployment, Vercel domain attachment, live cookies and provider delivery are external acceptance gates; repository configuration alone does not complete them. Local development keeps its existing same-origin API path and .env.

## Fresh production launch approved 2026-12-05

Production starts with an empty database; existing local data and keys stay unchanged. Use the privately supplied backend.production.env as `/opt/echo/.env` with mode 0600. It selects COMPOSE_PROJECT_NAME=echo-production and subnet 172.29.53.0/24 to avoid local-stack reuse. Do not import a local database with this new encryption key. No seeded/demo accounts are installed.

On a new AWS host with Docker Compose installed and DNS pointing at it:

```sh
cd /opt/echo
chmod 600 .env
docker compose build
docker compose up -d db redis
docker compose run --rm migrate
docker compose run --rm api python manage.py create_echo_admin
docker compose up -d --wait
docker compose ps
```

Enter the first administrator email and password interactively. No login password is embedded in the environment file. Then sign in on echo.onesmarter.com, add actual sender accounts, test their SMTP/IMAP connections, create recipient groups and templates, and schedule a controlled test campaign. Email-alert SMTP fields must be filled with a dedicated mailbox before alerts can work; backup storage and keys need the separate operations setup.

This is a fresh-key installation, not a rotation of the existing local database. Production secrets are delivered privately and excluded from GitHub. Domain configuration does not create an AWS server or attach a Vercel domain automatically.
