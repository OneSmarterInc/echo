"""Header-safe personalization, including historical imported names."""
import unicodedata


def clean_contact_text(value):
    return ' '.join(''.join(' ' if unicodedata.category(c) == 'Cc' else c for c in value).split())


def first_name(value):
    words = clean_contact_text(value).split()
    return words[0] if words else 'there'
