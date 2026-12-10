"""M08 L3 semantic memory: facts, hybrid recall, conflict resolution.

Design 4.4 recall score:
    w1*vector + w2*keyword + w3*time_decay + w4*importance + w5*emotion

Vector retrieval is pluggable via ``EmbeddingProvider`` so Mem0/Qdrant can be
dropped in later; the default provider uses lexical overlap (no external deps).

The hybrid scoring shape is informed by publicly described hybrid-recall
approaches in agent memory frameworks; this implementation is authored here.
"""

from __future__ import annotations

import math
import re
import time
from typing import Protocol

from src.storage.repository import Repository


class EmbeddingProvider(Protocol):
    def similarity(self, a: str, b: str) -> float: ...

    def embed(self, text: str) -> list[float]: ...


class LexicalEmbedding:
    """Zero-dependency fallback: token overlap as a pseudo-embedding."""

    def _tokens(self, text: str) -> set[str]:
        # CJK bigrams + ascii words
        ascii_words = set(re.findall(r"[a-zA-Z0-9]+", text.lower()))
        cjk = re.sub(r"[^一-鿿]", "", text)
        bigrams = {cjk[i:i + 2] for i in range(len(cjk) - 1)}
        return ascii_words | bigrams

    def embed(self, text: str) -> list[float]:
        return sorted(self._tokens(text))

    def similarity(self, a: str, b: str) -> float:
        ta, tb = self._tokens(a), self._tokens(b)
        if not ta or not tb:
            return 0.0
        return len(ta & tb) / len(ta | tb)


DEFAULT_WEIGHTS = {
    "vector": 0.4,
    "keyword": 0.2,
    "time": 0.15,
    "importance": 0.15,
    "emotion": 0.10,
}


class SemanticMemory:
    def __init__(
        self,
        repository: Repository,
        embedder: EmbeddingProvider | None = None,
        weights: dict[str, float] | None = None,
    ) -> None:
        self.repo = repository
        self.embedder = embedder or LexicalEmbedding()
        self.weights = {**DEFAULT_WEIGHTS, **(weights or {})}

    # --- write ------------------------------------------------------------
    def remember(
        self,
        fact: str,
        tenant_id: str = "default",
        user_id: str = "user",
        persona_id: str = "",
        kind: str = "preference",
        importance: float = 0.5,
        confidence: float = 1.0,
    ) -> int:
        """Add a fact; supersede an existing fact of the same kind that is
        semantically near-identical (conflict resolution with history kept)."""
        existing = self.repo.get_facts(tenant_id, user_id, persona_id)
        dup = next(
            (f for f in existing
             if f["kind"] == kind and self.embedder.similarity(f["fact"], fact) >= 0.4),
            None,
        )
        new_id = self.repo.add_fact(
            fact, tenant_id, user_id, persona_id, kind, importance, confidence
        )
        if dup and float(dup["confidence"]) > confidence:
            # old fact is stronger: drop the weaker new one
            self.repo.remove_fact(new_id)
            new_id = int(dup["id"])
        elif dup:
            # new fact is equally or more confident: supersede with history kept
            self.repo.supersede_fact(int(dup["id"]), new_id)
        return new_id

    def forget(self, fact_id: int) -> None:
        self.repo.remove_fact(fact_id)

    # --- read -------------------------------------------------------------
    def _keyword_score(self, query: str, fact: str) -> float:
        q = set(re.findall(r"[一-鿿]{1,2}|[a-zA-Z0-9]+", query.lower()))
        f = set(re.findall(r"[一-鿿]{1,2}|[a-zA-Z0-9]+", fact.lower()))
        if not q or not f:
            return 0.0
        return len(q & f) / len(q)

    def recall(
        self,
        query: str,
        tenant_id: str = "default",
        user_id: str = "user",
        persona_id: str = "",
        top_k: int = 5,
        emotion_hint: float = 0.0,
        now: float | None = None,
    ) -> list[dict[str, object]]:
        """Hybrid recall over active facts, scored and ranked."""
        now = now if now is not None else time.time()
        facts = self.repo.get_facts(tenant_id, user_id, persona_id)
        scored: list[dict[str, object]] = []
        for fact in facts:
            vec = self.embedder.similarity(query, fact["fact"])
            kw = self._keyword_score(query, fact["fact"])
            age_days = max(0.0, (now - float(fact["valid_from"])) / 86400.0)
            decay = math.exp(-age_days / 30.0)  # 30-day half-life-ish
            importance = float(fact["importance"])
            emotion = emotion_hint * 0.5 if fact["kind"] == "emotion" else 0.0
            score = (
                self.weights["vector"] * vec
                + self.weights["keyword"] * kw
                + self.weights["time"] * decay
                + self.weights["importance"] * importance
                + self.weights["emotion"] * emotion
            )
            scored.append({**fact, "score": round(score, 4)})
        scored.sort(key=lambda x: float(x["score"]), reverse=True)
        return scored[:top_k]

    def context(self, query: str, tenant_id: str = "default", user_id: str = "user",
                persona_id: str = "", top_k: int = 5) -> str:
        """Format recalled facts for prompt injection."""
        facts = self.recall(query, tenant_id, user_id, persona_id, top_k)
        lines = [f"- {f['fact']}" for f in facts if float(f["score"]) > 0.05]
        return "关于用户的记忆：\n" + "\n".join(lines) if lines else ""
