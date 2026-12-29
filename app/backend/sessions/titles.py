"""Keep current labels separate from the original task used for matching."""

import hashlib


def task_match(title):
    """Compare full titles before display truncation without saving prompt text."""
    normalized = " ".join(title.split()).casefold()
    if (not normalized or normalized in {
            "untitled task", "new chat", "unnamed session", "untitled", "new session",
            "continue", "continue.", "resume", "continue working",
        } or normalized.startswith(("<send_user_message_", "# files mentioned by the user:",
                                    "delegated task ·", "# agents.md instructions"))):
        return None
    return hashlib.sha256(normalized.encode("utf-8", "replace")).hexdigest()


def session_name(value):
    """A display name can change independently of the task that started the thread."""
    if not isinstance(value, str):
        return ""
    value = " ".join(value.split())
    if value.casefold() in ("untitled task", "new chat", "guardian review", "unnamed session"):
        return ""
    return value[:170]


def claude_custom_title(item, path):
    if not isinstance(item, dict) or item.get("type") != "custom-title":
        return None
    title = item.get("customTitle")
    if (item.get("sessionId") != path.stem or item.get("isSidechain")
            or not isinstance(title, str)):
        return None
    display = session_name(title)
    return display, task_match(title) if display else None
