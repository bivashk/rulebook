"""One bounded model decision per turn. Policy claims come directly from tool results."""

from datetime import date
from threading import BoundedSemaphore
from typing import Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from regqa.config import get_settings
from regqa.feed import FeedRequest, recommendations
from regqa.placements import Candidate, Skill, Slug, match_jobs
from regqa.search import Question, answer, history

_model_slots = BoundedSemaphore(4)


class AgentTurn(FeedRequest):
    question: str = Field(min_length=3, max_length=500)
    catalog: Slug | None = None
    skills: list[Skill] = Field(default_factory=list, max_length=50)
    previous_question: str | None = Field(default=None, max_length=500)


class ToolCall(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tool: Literal["lookup", "history", "changes", "placements"]
    query: str = Field(min_length=3, max_length=500)
    admission_year: int | None = Field(default=None, ge=1900, le=2200)
    program: str | None = Field(default=None, pattern=r"^[A-Z][A-Z0-9._-]{0,30}$")
    as_of: date | None = None


class AgentUnavailable(RuntimeError):
    pass


def plan(turn: AgentTurn) -> ToolCall:
    settings = get_settings()
    prompt = (
        "Select one Rulebook tool. lookup answers a policy question. history retrieves "
        "versions of one clause. changes lists applicable academic amendments. placements finds "
        "jobs or internships matching career interests and skills. Questions about internship "
        "allowance policies still use lookup. Resolve pronouns "
        "using previous_question. query is a short standalone search question, never an "
        "answer. Only set program, admission_year or as_of when the latest question "
        "explicitly changes it. A batch year changes admission_year only. Otherwise use null. "
        "An admission year is not an as-of date. Do not invent policies."
    )
    body = {
        "model": settings.llm_model,
        "temperature": 0,
        "max_tokens": 250,
        "messages": [
            {"role": "system", "content": prompt},
            {"role": "user", "content": turn.model_dump_json()},
        ],
        "response_format": {
            "type": "json_schema",
            "json_schema": {
                "name": "rulebook_tool",
                "schema": ToolCall.model_json_schema(),
            },
        },
    }
    headers = (
        {"Authorization": "Bearer " + settings.llm_api_key.get_secret_value()}
        if settings.llm_api_key
        else {}
    )
    if not _model_slots.acquire(blocking=False):
        raise AgentUnavailable("The agent is busy. Try again shortly.")
    try:
        response = httpx.post(
            settings.llm_base_url.rstrip("/") + "/chat/completions",
            json=body,
            headers=headers,
            timeout=45,
        )
        response.raise_for_status()
        content = response.json()["choices"][0]["message"]["content"]
        return ToolCall.model_validate_json(content)
    except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError) as exc:
        raise AgentUnavailable(
            "Agent unavailable. Check the model endpoint or use rule search."
        ) from exc
    finally:
        _model_slots.release()


def run_turn(turn: AgentTurn) -> dict:
    call = plan(turn)
    fields = turn.model_dump(include=set(Question.model_fields))
    fields.update(call.model_dump(exclude={"tool", "query"}, exclude_none=True))
    fields["question"] = call.query
    try:
        question = Question.model_validate(fields)
    except ValidationError as exc:
        raise AgentUnavailable(
            "The model returned an invalid student context. Rephrase the question."
        ) from exc
    result = {"tool": call.tool, "context": question.model_dump(mode="json")}
    if call.tool == "placements":
        if not turn.catalog:
            result["clarification"] = "Select a placement catalog to find matching openings."
        else:
            result["placements"] = match_jobs(
                Candidate(
                    catalog=turn.catalog,
                    program=question.program,
                    as_of=question.as_of,
                    interests=call.query,
                    skills=turn.skills,
                )
            )
            result["catalog"] = turn.catalog
    elif call.tool == "changes":
        result["feed"] = recommendations(
            FeedRequest(**fields, topics=turn.topics, since=turn.since)
        )
    else:
        result["lookup"] = answer(question)
        if call.tool == "history":
            evidence = result["lookup"]["answers"] or result["lookup"]["related_evidence"]
            keys = {row["rule_key"] for row in evidence if row.get("rule_key")}
            result["history"] = history(turn.corpus, keys.pop()) if len(keys) == 1 else []
    return result
