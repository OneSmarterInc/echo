"""Keep unsubscribe capabilities out of rendered messages and tracebacks."""
import logging
import re
from urllib.parse import unquote

TOKEN_PATH = re.compile(r"(/api/(?:unsubscribe(?:-preview)?|tracking/pixel)/)[^/\s?\"'<>]+", re.IGNORECASE)
ENCODED_BYTES = re.compile(r"(?:%[0-9a-f]{2})+", re.IGNORECASE)


def redact(value: str) -> str:
    # Cover encoded request targets and Referer values as well as literal URLs.
    def decode(match):
        return ''.join(
            f'\\x{ord(char):02x}' if ord(char) < 32 or ord(char) == 127 else char
            for char in unquote(match.group())
        )

    for _ in range(2):
        value = ENCODED_BYTES.sub(decode, value)
    return TOKEN_PATH.sub(r"\1[redacted]", value)


class RedactingFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record))
