import html
import imaplib
import ipaddress
import socket
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr

import bleach
from bleach.css_sanitizer import CSSSanitizer, ALLOWED_CSS_PROPERTIES
from lxml import html as lxml_html
from cryptography.fernet import Fernet, MultiFernet
from django.conf import settings
from premailer import transform


def credential_cipher():
    return MultiFernet([Fernet(key.strip().encode()) for key in settings.CREDENTIAL_KEY.split(',')])


def encrypt(value: str) -> str:
    return credential_cipher().encrypt(value.encode()).decode()


def decrypt(value: str) -> str:
    return credential_cipher().decrypt(value.encode()).decode()


def validate_host(host: str) -> None:
    if host.lower() not in settings.MAIL_HOST_ALLOWLIST:
        raise ValueError('Mail server is not in the administrator host allowlist.')
    addresses = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    if not addresses or any(not ipaddress.ip_address(a[4][0]).is_global for a in addresses):
        raise ValueError('Mail servers must resolve only to public addresses.')


def smtp(sender):
    validate_host(sender.host)
    context = ssl.create_default_context()
    if sender.port == 465:
        client = smtplib.SMTP_SSL(sender.host, 465, timeout=25, context=context)
    elif sender.port == 587:
        client = smtplib.SMTP(sender.host, 587, timeout=25)
        client.ehlo()
        client.starttls(context=context)
        client.ehlo()
    else:
        raise ValueError('Only TLS port 465 or STARTTLS port 587 is supported.')
    try:
        client.login(sender.email, decrypt(sender.credential))
    except Exception:
        client.close()
        raise
    return client


def imap(sender):
    validate_host(sender.imap)
    client = imaplib.IMAP4_SSL(sender.imap, 993, ssl_context=ssl.create_default_context(), timeout=25)
    try:
        client.login(sender.email, decrypt(sender.credential))
    except Exception:
        client.shutdown()
        raise
    return client


def render_html(source: str, css: str, name: str, design=None) -> str:
    design = design or {}
    accent = design.get('accent', '#dc304c')
    radius = str(design.get('radius', 6)) + 'px'
    css = css.replace('var(--accent)', accent).replace('var(--radius)', radius)
    from .personalization import personalize
    source = personalize(source, name if isinstance(name, dict) else {'first_name': name or ''}, escape=True)
    # Remove active content before inlining; removing only tags would expose CSS/script text.
    tree = lxml_html.document_fromstring(source or '<div></div>')
    for node in tree.xpath('//script|//iframe|//object|//embed|//link|//meta|//base|//form|//svg|//math'):
        node.drop_tree()
    source = lxml_html.tostring(tree, encoding='unicode')
    # Never fetch stylesheets, images, or URLs during email rendering.
    inline = transform(source or '<div></div>', css_text=css, allow_network=False,
                       allow_loading_external_files=False, disable_validation=True, exclude_pseudoclasses=False,
                       include_star_selectors=True, disable_leftover_css=True)
    tree = lxml_html.document_fromstring(inline)
    for node in tree.xpath('//style|//script|//head'):
        node.drop_tree()
    body = tree.find('body')
    if body is not None:
        body.tag = 'div'  # Preserve body styles when embedding the safe email fragment.
        inline = lxml_html.tostring(body, encoding='unicode')
    else:
        inline = lxml_html.tostring(tree, encoding='unicode')
    layout_properties = {'padding', 'padding-top', 'padding-right', 'padding-bottom', 'padding-left',
                         'margin', 'margin-top', 'margin-right', 'margin-bottom', 'margin-left',
                         'max-width', 'min-width', 'max-height', 'min-height', 'border', 'border-top',
                         'border-right', 'border-bottom', 'border-left', 'border-width', 'border-style',
                         'border-radius', 'box-sizing', 'border-spacing', 'table-layout', 'word-break',
                         'overflow-wrap'}
    return bleach.clean(inline, tags=['div', 'p', 'span', 'br', 'h1', 'h2', 'h3', 'table',
                        'tbody', 'thead', 'tr', 'td', 'th', 'a', 'img', 'strong', 'em', 'ul', 'ol', 'li', 'hr'],
                        attributes={'*': ['style'], 'a': ['href'], 'img': ['src', 'alt', 'width', 'height'],
                                    'table': ['width', 'cellpadding', 'cellspacing'], 'td': ['width', 'align']},
                        protocols=['https', 'mailto'], css_sanitizer=CSSSanitizer(allowed_css_properties=ALLOWED_CSS_PROPERTIES | layout_properties), strip=True)


def plain_from_html(source):
    from html.parser import HTMLParser

    class TextParser(HTMLParser):
        def __init__(self):
            super().__init__(convert_charrefs=True)
            self.parts = []
            self.hidden = 0

        def handle_starttag(self, tag, attrs):
            if tag in {'script', 'style', 'head'}:
                self.hidden += 1
            if not self.hidden and tag in {'p', 'div', 'br', 'tr', 'li', 'h1', 'h2', 'h3'}:
                self.parts.append('\n')

        def handle_endtag(self, tag):
            if tag in {'script', 'style', 'head'}:
                self.hidden = max(0, self.hidden - 1)
            if not self.hidden and tag in {'p', 'div', 'tr', 'li'}:
                self.parts.append('\n')

        def handle_data(self, data):
            if not self.hidden:
                self.parts.append(data)

    parser = TextParser()
    parser.feed(source)
    return '\n'.join(line.strip() for line in ''.join(parser.parts).splitlines() if line.strip())


def build_message(outbound):
    enrollment = outbound.enrollment
    sender = enrollment.sender
    msg = EmailMessage()
    from .sender_identity import from_address, from_name, reply_to_address
    address = from_address(sender, getattr(enrollment, 'from_email', ''))
    name = from_name(sender, getattr(enrollment, 'from_name', ''))
    msg['From'] = formataddr((name, address))
    reply_to = reply_to_address(sender)
    if reply_to:
        msg['Reply-To'] = reply_to
    elif address.lower() != sender.email.lower():
        msg['Reply-To'] = formataddr((from_name(sender), sender.email))
    msg['To'] = enrollment.email
    msg['Subject'] = outbound.subject
    msg['Message-ID'] = outbound.message_id
    if outbound.read_receipt_requested and not outbound.is_reply:
        msg['Disposition-Notification-To'] = sender.email
    if outbound.in_reply_to:
        msg['In-Reply-To'] = outbound.in_reply_to
        msg['References'] = outbound.in_reply_to
    opt_out = getattr(outbound, 'preview_unsubscribe_url', None)
    if not outbound.is_reply:
        from .opt_out import unsubscribe_url
        opt_out = unsubscribe_url(enrollment)
    if opt_out:
        msg['List-Unsubscribe'] = f'<{opt_out}>'
        msg['List-Unsubscribe-Post'] = 'List-Unsubscribe=One-Click'
    content_html = outbound.html
    if not outbound.is_reply:
        step = enrollment.campaign.config['steps'][outbound.step]
        if step.get('format') == 'html':
            from .personalization import values_for
            content_html = render_html(step.get('html', ''), step.get('css', ''), values_for(enrollment), step)
    plain = plain_from_html(content_html) if content_html else outbound.body
    if sender.signature_html:
        plain += '\n\n' + bleach.clean(sender.signature_html, tags=[], strip=True)
    if opt_out:
        plain += '\n\nUnsubscribe. ' + opt_out
    msg.set_content(plain)
    track_image = outbound.image_tracking and not outbound.is_reply
    if content_html or sender.signature_html or track_image or opt_out:
        content = content_html or '<p>' + html.escape(outbound.body).replace('\n', '<br>') + '</p>'
        if sender.signature_html:
            content += render_html(sender.signature_html, sender.signature_css, '')
        if track_image:
            from .tracking import pixel_url
            content += f'<img src="{html.escape(pixel_url(outbound.pk), quote=True)}" width="1" height="1" alt="" style="width:1px;height:1px;border:0;" />'
        if opt_out:
            content += f'<p style="font-size:11px;line-height:1.5;margin-top:20px;"><a href="{html.escape(opt_out, quote=True)}" style="color:#777;text-decoration:underline;">Unsubscribe.</a></p>'
        msg.add_alternative(content, subtype='html')
    return msg
