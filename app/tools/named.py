import re

from app.agent.deps import AgentDeps

GENERIC = {"test", "client", "clients", "the", "and", "group", "company", "ltd", "inc", "for"}


def _words(text: str) -> list[str]:
    return re.findall(r"[\w]+", text.lower())


def client_named(deps: AgentDeps, *labels: str) -> bool:
    """True when the current message mentions the client (by any of its labels)."""
    text = deps.user_text.lower()
    if not text:
        return True
    said = set(_words(text))
    for label in labels:
        label = (label or "").strip().lower()
        if label and label in text:
            return True
        if any(len(w) >= 3 and w not in GENERIC and w in said for w in _words(label)):
            return True
    return False
