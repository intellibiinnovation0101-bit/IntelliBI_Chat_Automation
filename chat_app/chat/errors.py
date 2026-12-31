"""Shared error type and clock (kept apart so the mixins can use them without importing the service)."""
import time


class ChatError(Exception):
    def __init__(self, code: str, text: str = ""):
        super().__init__(text or code)
        self.code, self.text = code, text or code


def now() -> int:
    return int(time.time())
