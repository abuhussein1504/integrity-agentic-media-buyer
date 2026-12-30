import re
from typing import Protocol

WORD_HINT = re.compile(r"\b(word|docx?|document|file|pdf)\b|ملف|وورد", re.IGNORECASE)
GENERIC = {"test", "client", "clients", "the", "and", "group", "company", "ltd", "inc", "for"}


class HasUserText(Protocol):
    @property
    def user_text(self) -> str: ...


def _words(text: str) -> list[str]:
    return re.findall(r"[\w]+", text.lower())


def client_named(deps: HasUserText, *labels: str) -> bool:
    """True when the current message mentions the client (by any of its labels)."""
    text = deps.user_text.lower()
    if not text:  # a job or a direct call: the names come from the schedule itself
        return True
    said = set(_words(text))
    for label in labels:
        label = (label or "").strip().lower()
        if label and label in text:
            return True
        if any(len(w) >= 3 and w not in GENERIC and w in said for w in _words(label)):
            return True
    return False


def wants_word(deps: HasUserText) -> bool:
    """True when the current message asks for a Word file or a document."""
    return not deps.user_text or bool(WORD_HINT.search(deps.user_text))
