"""zh-Hant → English query translation via a small local LLM (mlx-lm).

PRD §10 路徑乙: translate the query to English, then run full English retrieval —
including FTS, the route multilingual embeddings can't feed (§7.2). This is a
**benchmark arm only**: production ``atta search`` stays pure 路徑甲 until the
benchmark says otherwise (§7.2 "先實作甲，benchmark 後決定要不要加乙").

Uses the registry's ``summarizer`` role (a ~3B instruct model), shared with the
M2 collection summarizer (#028). The model is **lazy-loaded** on the first
:func:`translate_query` call — importing this module loads no weights. The id is
read through the registry, so ``ATTA_MODEL_SUMMARIZER`` overrides it.
"""

from __future__ import annotations

import logging

from atta.models import registry

log = logging.getLogger(__name__)

# Queries are short; a small cap keeps translation fast and stops the model from
# rambling into an answer instead of a translation.
_MAX_TOKENS = 128

# The prompt guards against the model *answering* the query instead of translating
# it, and against quoting/prefixing the output (cleaned up in _clean as a backstop).
_TRANSLATE_PROMPT = (
    "You are a translator for an image-search engine. Translate the following "
    "search query to English. Output ONLY the English translation on a single "
    "line — no quotes, no explanation, no preamble. If it is already English, "
    "output it unchanged.\n\nQuery: {query}"
)


def translate_query(text: str) -> str:
    """Translate a (zh-Hant) image-search query to English.

    Returns the input unchanged for empty/blank text or when the model produces
    nothing usable — callers always get a non-empty query back when given one.
    """
    if not text or not text.strip():
        return text
    query = text.strip()
    repo_id = registry.effective_repo_id("summarizer")
    try:
        raw = _generate(repo_id, query)
    except Exception as exc:  # never let a translation failure abort a bench run
        log.warning("query translation failed for %r (%s); using original", query, exc)
        return query
    return _clean(raw) or query


def _generate(repo_id: str, query: str) -> str:
    # repo_id is resolved inside llm.complete via the registry; kept in the
    # signature so existing callers/tests stay stable.
    from atta import llm

    return llm.complete(_TRANSLATE_PROMPT.format(query=query), max_tokens=_MAX_TOKENS)


# Leading labels the model sometimes prepends despite the prompt.
_PREFIXES = ("translation:", "english:", "english translation:", "query:")


def _clean(raw: str) -> str:
    """Reduce raw model output to a bare one-line English query."""
    if not raw:
        return ""
    line = next((ln.strip() for ln in raw.splitlines() if ln.strip()), "")
    lowered = line.lower()
    for prefix in _PREFIXES:
        if lowered.startswith(prefix):
            line = line[len(prefix) :].strip()
            break
    return line.strip().strip('"').strip("'").strip()
