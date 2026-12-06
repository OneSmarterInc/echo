"""Header-safe personalization, including historical imported names."""
import unicodedata


def clean_contact_text(value):
    return ' '.join(''.join(' ' if unicodedata.category(c) == 'Cc' else c for c in value).split())


def first_name(value):
    words = clean_contact_text(value).split()
    return words[0] if words else ''


def values_for(contact):
    values = {'email': contact.email, 'name': contact.name, 'company': contact.company,
              'first_name': first_name(contact.name),
              'last_name': ' '.join(clean_contact_text(contact.name).split()[1:])}
    values.update(contact.attributes or {})
    return values


def personalize(source, values, escape=False):
    import re
    import html
    def replace(match):
        value = clean_contact_text(str(values.get(match.group(1), '') or ''))
        return html.escape(value, quote=True) if escape else value
    return re.sub(r'{{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*}}', replace, source)
