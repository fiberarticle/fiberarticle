"""Skills: how to do one kind of work well. The agent sees only their names and
purpose until it needs one, so many skills cost almost nothing."""

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Skill:
    name: str
    title: str
    use: str
    text: str


def _read(path: Path) -> Skill:
    head, _, text = path.read_text(encoding="utf-8").partition("\n---\n")
    facts = dict(line.split(": ", 1) for line in head.splitlines() if ": " in line)
    return Skill(path.stem, facts["title"], facts["use"], text.strip())


SKILLS = {s.name: s for s in map(_read, sorted(Path(__file__).parent.glob("*.md")))}
