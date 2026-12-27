"""Deterministic local embeddings for semantic cache (no external model)."""

from __future__ import annotations

import hashlib
import math
import re
import unicodedata

# Every script counts: dropping non-Latin words made different Arabic prompts identical.
_TOKEN_RE = re.compile(r"\w+")


def tokenize(text: str) -> list[str]:
    normalized = unicodedata.normalize("NFKD", text or "").casefold()
    # Combining marks (accents, Arabic vowels) would otherwise split words apart.
    stripped = "".join(c for c in normalized if not unicodedata.combining(c))
    return _TOKEN_RE.findall(stripped)


def embed_text(text: str, *, dims: int = 64) -> list[float]:
    """Hashing-trick bag-of-tokens embedding; L2-normalized.

    Deterministic and dependency-free so Core can ship semantic cache without
    calling an external embedding provider (which would itself need governance).
    """
    vec = [0.0] * dims
    tokens = tokenize(text)
    if not tokens:
        return vec
    for tok in tokens:
        digest = hashlib.sha256(tok.encode("utf-8")).digest()
        idx = int.from_bytes(digest[:4], "big") % dims
        sign = 1.0 if digest[4] % 2 == 0 else -1.0
        weight = 1.0 + (digest[5] / 255.0)
        vec[idx] += sign * weight
    norm = math.sqrt(sum(v * v for v in vec))
    if norm <= 0:
        return vec
    return [v / norm for v in vec]


def cosine_similarity(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    return float(sum(x * y for x, y in zip(a, b, strict=True)))


def prompt_fingerprint(text: str) -> str:
    normalized = " ".join(tokenize(text))
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()
