from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Slug = str


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Corpus(StrictModel):
    id: str = Field(pattern=r"^[a-z0-9-]+$")
    title: str = Field(min_length=1, max_length=200)
    is_demo: bool
    coverage_note: str = Field(min_length=20)


class FixturePage(StrictModel):
    page_number: int = Field(ge=1)
    text: str = Field(min_length=1)


class Source(StrictModel):
    id: str = Field(pattern=r"^[a-z0-9-]+$")
    title: str = Field(min_length=1)
    url: str
    sha256: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    path: str | None = None
    issued_on: date | None = None
    pages: list[FixturePage] = Field(default_factory=list)


class Rule(StrictModel):
    id: str = Field(pattern=r"^[a-z0-9-]+$")
    rule_key: str = Field(pattern=r"^[a-z0-9.-]+$")
    title: str = Field(min_length=1)
    source_id: str
    page_number: int = Field(ge=1)
    quote: str = Field(min_length=20)
    keywords: str = ""
    program: str = Field(default="ALL", pattern=r"^[A-Z][A-Z0-9._-]{0,30}$")
    cohort_from: int = Field(default=1900, ge=1900, le=2200)
    cohort_to: int = Field(default=2201, ge=1901, le=2201)
    effective_from: date | None = None
    effective_to: date | None = None
    precision: Literal["exact", "observed", "unknown"]
    reviewed_by: str | None = Field(default=None, min_length=1)
    reviewed_on: date | None = None
    effective_evidence: str = Field(min_length=10)
    supersedes: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_intervals(self):
        if self.cohort_to <= self.cohort_from:
            raise ValueError("cohort_to is exclusive and must follow cohort_from")
        if self.effective_to and self.effective_from and self.effective_to <= self.effective_from:
            raise ValueError("effective_to is exclusive and must follow effective_from")
        if self.precision == "exact" and not self.effective_from:
            raise ValueError("exact rules require an effective_from date")
        if bool(self.reviewed_by) != bool(self.reviewed_on):
            raise ValueError("reviewer and review date must be supplied together")
        if self.supersedes and (self.precision != "exact" or not self.reviewed_by):
            raise ValueError("only reviewed rules with exact dates can supersede another rule")
        return self


class Manifest(StrictModel):
    corpus: Corpus
    sources: list[Source] = Field(min_length=1)
    rules: list[Rule] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_references(self):
        sources = {s.id: s for s in self.sources}
        rules = {r.id: r for r in self.rules}
        if len(sources) != len(self.sources) or len(rules) != len(self.rules):
            raise ValueError("source and rule identifiers must be unique")
        for source in self.sources:
            if self.corpus.is_demo:
                if not source.pages or source.path or source.sha256:
                    raise ValueError("demo sources must contain only fixture pages")
            elif source.pages or not source.sha256:
                raise ValueError("real sources require a pinned PDF hash; fixture pages forbidden")
            if len({p.page_number for p in source.pages}) != len(source.pages):
                raise ValueError("duplicate page numbers")
            if not source.url.startswith("https://"):
                raise ValueError("source URLs must use HTTPS")
        for rule in self.rules:
            if rule.source_id not in sources:
                raise ValueError(f"unknown source: {rule.source_id}")
            for old_id in rule.supersedes:
                old = rules.get(old_id)
                if old is None or old.id == rule.id or old.rule_key != rule.rule_key:
                    raise ValueError("amendments must target a different rule with the same key")
                if old.program != "ALL" and rule.program != old.program:
                    raise ValueError("amendment program must be within the original scope")
                if rule.cohort_from < old.cohort_from or rule.cohort_to > old.cohort_to:
                    raise ValueError("amendment cohort must be within the original scope")
                if old.precision != "exact" or rule.effective_from <= old.effective_from:
                    raise ValueError("amendment must take effect after an exact original rule")
        # Strictly increasing effective dates also make cycles impossible.
        return self
