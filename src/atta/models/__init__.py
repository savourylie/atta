"""atta model management: the pinned registry and weight prefetch/inspection.

Model *loading* lives in the consuming tickets (007 caption, 009 embeddings,
019 summarizer); this package only pins repo ids and manages the local
Hugging Face cache.
"""

from atta.models import registry

__all__ = ["registry"]
