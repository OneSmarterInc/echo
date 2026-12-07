from html import escape


def render_page(enrollment, complete=False, preview=False):
    local, domain = enrollment.email.rsplit('@', 1)
    address = escape(local[:1] + '***@' + domain)
    sender = escape(getattr(enrollment, 'from_name', '').strip() or enrollment.sender.name or enrollment.sender.email)
    title = 'You have been unsubscribed' if complete else 'Unsubscribe from our emails'
    content = '<p>Your address is blocked from future campaign emails, follow-ups, preview sends and inbox replies from this portal. Messages already being sent may still arrive.</p>' if complete else '<p>Confirm below to stop future emails from this portal. No login is needed.</p><form method="post"><button type="submit">Unsubscribe</button></form>'
    if preview:
        title = 'Unsubscribe preview complete' if complete else 'Preview unsubscribe'
        content = ('<p>This was a test. You have not been unsubscribed and your email preferences have not changed.</p>' if complete else '<p>This is a preview only. Confirming will not unsubscribe you or change your email preferences.</p><form method="post"><button type="submit">Unsubscribe</button></form>')
    return f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>{title} · OneSmarter Echo</title><style>body{{margin:0;background:#101115;color:#f4f4f5;font:16px/1.6 system-ui,sans-serif}}main{{max-width:440px;margin:10vh auto;padding:28px;background:#1a1b21;border:1px solid #34353d;border-radius:14px}}h1{{font-size:26px;line-height:1.3}}button{{background:#c82342;color:white;border:0;border-radius:6px;padding:12px 20px;font:inherit;cursor:pointer}}button:focus-visible{{outline:3px solid white;outline-offset:4px}}@media(max-width:520px){{main{{margin:24px 16px;padding:22px}}}}</style></head><body><main><p>OneSmarter Echo</p><h1>{title}</h1><p>Sender: <strong>{sender}</strong><br>Recipient: <strong>{address}</strong></p>{content}</main></body></html>'''
