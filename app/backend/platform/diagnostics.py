"""Local, bounded diagnostics. Never format exception values, paths or tracebacks."""
import logging
from logging.handlers import RotatingFileHandler


class Diagnostics:
    def __init__(self, folder):
        self.handler = RotatingFileHandler(folder / "office.log", maxBytes=128 * 1024,
                                           backupCount=2, encoding="utf8", delay=True)
        self.handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
        self.logger = logging.Logger("incubator")
        self.logger.addHandler(self.handler)

    def failure(self, area, exception):
        self.logger.warning("%s %s", area, type(exception).__name__)

    def close(self):
        self.handler.close()
