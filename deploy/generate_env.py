"""Generate local deployment secrets without printing them or overwriting an existing file."""
import base64
import os
import secrets
from pathlib import Path

root = Path(__file__).resolve().parent.parent
destination = root / '.env'
if destination.exists():
    raise SystemExit('.env already exists; it was not changed.')
content = (root / '.env.example').read_text(encoding='utf-8')
for key, value in {
    'DJANGO_SECRET_KEY': secrets.token_urlsafe(64),
    'ECHO_CREDENTIAL_KEY': base64.urlsafe_b64encode(secrets.token_bytes(32)).decode(),
    'POSTGRES_PASSWORD': secrets.token_urlsafe(40),
}.items():
    content = content.replace(f'{key}=\n', f'{key}={value}\n')
with destination.open('x', encoding='utf-8') as handle:
    handle.write(content)
os.chmod(destination, 0o600)
print('Created .env. Set the domain, public URL, allowed hosts, and approved mailbox servers before deployment.')
