"""Common recognition of explicit catalog title annotations."""
import re

_ANNOTATION = re.compile(
    r"\s+\+\s+(?=(?:windows\s+\d+\s+fix\b|bonus\s+(?:ost|soundtrack|content)\b|update\s+\d+\b|all\s+dlcs?\b))",
    re.IGNORECASE,
)
_VERSION = re.compile(
    r"(?:\s*[,–—-]\s*|\s+)(?=v(?:ersion)?\.?\s*\d+(?:\.\d+)+(?:\b|$)|build\s+\d+\b)",
    re.IGNORECASE,
)

def strip_annotations(title):
    value = str(title or "").strip()
    match = _ANNOTATION.search(value)
    # Preserve the original string when an earlier plus may be part of the
    # official title or a named add-on. Existing identity rules handle it.
    cleaned = value[:match.start()] if match and " + " not in value[:match.start()] else value
    cleaned = _VERSION.split(cleaned, maxsplit=1)[0]
    return cleaned.rstrip(" ,;–—-") or value
