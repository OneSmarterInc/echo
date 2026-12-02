import logging

from gunicorn.glogging import Logger
from .safe_logging import redact


class RedactedOutput(logging.Formatter):
    def __init__(self, delegate):
        super().__init__()
        self.delegate = delegate or logging.Formatter()

    def format(self, record):
        return redact(self.delegate.format(record))


class SafeLogger(Logger):
    def setup(self, cfg):
        super().setup(cfg)
        for logger in (self.access_log, self.error_log):
            for handler in logger.handlers:
                handler.setFormatter(RedactedOutput(handler.formatter))
