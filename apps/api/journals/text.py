"""Turning text into terms. The index build and the live matcher must split
text in exactly the same way, so both use this file and nothing else."""

import re
import unicodedata

_WORD = re.compile(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*|[0-9]+[a-z]+")

STOPWORDS = frozenset(
    """a about above across after again against all almost along already also although always among an
    and another any are around as at be because been before being below best better between both but by can
    cannot could did do does doing done down due during each either else enough especially etc even ever every
    few first for four from further had has have having he her here hers high higher him his how however i if in
    include included includes including indeed instead into is it its itself just kind known large largely last
    least less like likely low lower made mainly make makes many may me might more moreover most mostly much
    must my near nearly new next no nor not now obtain obtained of off often on once one only or other others
    our out over overall own part per perhaps possible present presented previously quite rather recent
    recently regarding respectively same second seem several shall she should show showed shown shows
    significant significantly similar since so some such than that the their them then there therefore these
    they third this those three through throughout thus to together too toward towards two under until up upon
    us use used useful uses using usually various very via was we well were what when where whether which while
    who whom whose why will with within without would year years yet you your
    abstract aim aims analysis approach article based case conclusion conclusions data effect effects
    evaluate evaluation evidence examine examined examines find finding findings found important increase
    increased introduction investigate investigated investigates investigation method methods novel objective
    objectives paper performance propose proposed proposes provide provides purpose research result results
    review studied studies study suggest suggests work works de la le les des du et en el los las del und der
    die das von mit para por con una uno""".split()
)


def _singular(word: str) -> str:
    """Folds plain plurals only. A real stemmer merges words that belong to
    different fields (organic and organisation, for one)."""
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 4 and word.endswith(("sses", "shes", "ches", "xes", "zes")):
        return word[:-2]
    if len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


def fold(text: str) -> str:
    if text and text.isascii():  # most titles, and there is nothing to fold
        return text.lower()
    text = unicodedata.normalize("NFKD", text or "")
    if not text.isascii():
        text = "".join(c for c in text if c.isascii() or not unicodedata.combining(c))
    return text.lower()


def words(text: str) -> list[str]:
    found: list[str] = []
    for match in _WORD.finditer(fold(text)):
        token = match.group()
        for piece in token.split("-") if "-" in token else (token,):
            if len(piece) > 1 and piece not in STOPWORDS:
                found.append(_singular(piece))
            else:
                found.append("")
    return found


def spellings(word: str) -> tuple[str, ...]:
    """Every way a word can be written that `words` turns into this one."""
    return (word, f"{word}s", f"{word}es", f"{word[:-1]}ies")


def terms(text: str) -> list[str]:
    """Single words, plus pairs of neighbours ("deep learning")."""
    return with_pairs(words(text))


def with_pairs(tokens: list[str]) -> list[str]:
    out = [t for t in tokens if t]
    out.extend(f"{a} {b}" for a, b in zip(tokens, tokens[1:]) if a and b)
    return out


def norm_name(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", fold(name).replace("&", " and ")).strip()


def norm_issn(value: object) -> str:
    cleaned = re.sub(r"[^0-9X]", "", str(value or "").upper())
    return cleaned.zfill(8) if 6 <= len(cleaned) <= 8 else ""
