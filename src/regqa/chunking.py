"""Split at numbered clauses, retaining page boundaries and overlapping long clauses."""

import re


def chunks(text: str, max_chars: int = 1600, overlap: int = 180):
    sections = re.split(r"(?m)(?=^\s*\d+(?:\.\d+)+\s)", text.strip())
    for section in sections:
        section = section.strip()
        if not section:
            continue
        match = re.match(r"\d+(?:\.\d+)+\s+[^\n]{0,100}", section)
        heading = match.group(0) if match else None
        start = 0
        while start < len(section):
            end = min(start + max_chars, len(section))
            if end < len(section):
                boundary = section.rfind(" ", start + max_chars // 2, end)
                if boundary > start:
                    end = boundary
            yield heading, section[start:end].strip()
            if end == len(section):
                break
            start = end - overlap
