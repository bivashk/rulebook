"""Lexical query normalization shared by retrieval and evidence lookup."""

import re

_FILLER = frozenset(
    """what which how much many is are was were do does did the a an of for to
    in on my i me we us our can could should would must need required requirement requirements
    rule rules policy policies minimum maximum tell about apply applies applicable allowed
    student students please percentage percent limit get have has with under it if be as at
    from and or this that according college institute""".split()
)
_ALIASES = {
    "exams": "examination",
    "exam": "examination",
    "cgpa": "grade point average",
    "btech": "",
    "b.tech": "",
    "attend": "attendance",
    "absences": "absence",
}


def query_lexemes(conn, question: str) -> list[str]:
    words = re.findall(r"[a-z0-9.]+", question.lower())
    text = " ".join(_ALIASES.get(w, w) for w in words if w not in _FILLER)
    return conn.execute(
        "SELECT tsvector_to_array(to_tsvector('english', %s)) AS terms", (text,)
    ).fetchone()["terms"]
