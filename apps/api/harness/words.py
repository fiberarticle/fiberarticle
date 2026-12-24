"""Putting other people's words in front of a model."""

import re


def outside(text: str, origin: str) -> str:
    """Text written by someone else. The fence tells the model it is only
    information, and the text cannot close the fence itself."""
    text = re.sub(r"</?\s*outside_text", "< outside_text", text, flags=re.IGNORECASE)
    return f'<outside_text from="{origin.replace(chr(34), chr(39))[:120]}">\n{text}\n</outside_text>'


def clip(text: str, room: int, more: str = "") -> str:
    if len(text) <= room:
        return text
    cut = text[:room].rsplit(" ", 1)[0]
    return f"{cut}\n[Cut here: {len(text) - len(cut):,} more characters.{' ' + more if more else ''}]"
