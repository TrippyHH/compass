"""Literal matching rules shared by preload and offline retrieval evaluation."""

import re
import unicodedata


def normalized(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def whole_label(value: str, question: str) -> bool:
    if not value:
        return False
    # Chinese words can touch the surrounding text. Preserve identifier boundaries
    # for Latin names and codes so that e.g. A1 cannot match A10.
    left = r"(?<![a-z0-9_])" if re.match(r"[a-z0-9_]", value) else ""
    right = r"(?![a-z0-9_])" if re.match(r"[a-z0-9_]", value[-1]) else ""
    return re.search(left + re.escape(value) + right, question) is not None
