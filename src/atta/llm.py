"""Shared local text completion via the registry ``summarizer`` role (mlx-lm).

Both query translation (#019) and the collection summarizer (#028) need a small
local LLM; this is the one place that loads it (through the #026 manager, so it's
lazy + idle-unloaded + serialized) and runs a single-turn chat completion.
"""

from __future__ import annotations

from atta.models import registry
from atta.models.manager import MANAGER

_TEMPERATURE = 0.0  # deterministic by default


def complete(prompt: str, *, max_tokens: int, temperature: float = _TEMPERATURE) -> str:
    """Run one chat completion on the ``summarizer`` model and return its text."""
    from mlx_lm import generate
    from mlx_lm.sample_utils import make_sampler

    repo_id = registry.effective_repo_id("summarizer")
    messages = [{"role": "user", "content": prompt}]
    with MANAGER.lock:  # serialize GPU work + share the loaded model (§6.4)
        model, tokenizer = MANAGER.get("summarizer", lambda: _load(repo_id))
        prompt_ids = tokenizer.apply_chat_template(messages, add_generation_prompt=True)
        return generate(
            model,
            tokenizer,
            prompt_ids,
            max_tokens=max_tokens,
            sampler=make_sampler(temp=temperature),
            verbose=False,
        )


def _load(repo_id: str) -> tuple:
    from mlx_lm import load

    return load(repo_id)  # (model, tokenizer)
