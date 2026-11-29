"""Pure scoring for recommendations: no network, no database.

Same v1 rules as the standalone hints CLI, plus negative signals from disliked artists.
"""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass


def normalise(name: str) -> str:
    """Comparison key for artist names: trimmed, single spaces, case-folded."""
    return " ".join(str(name).split()).casefold()


def source_weight(count: int) -> float:
    """Diminishing returns: 100 listens is not 100x the signal of 1."""
    return math.log(1 + max(int(count), 0))


@dataclass(frozen=True)
class Source:
    key: str
    name: str
    weight: float


def top_sources(artists: list[dict], top_n: int) -> list[Source]:
    """artists: [{"key", "name", "count"}]. Keeps the top N by count."""
    ranked = sorted(artists, key=lambda a: (-a["count"], a["name"].casefold()))[:top_n]
    return [Source(a["key"], a["name"], source_weight(a["count"])) for a in ranked]


def median_weight(sources: list[Source]) -> float:
    return statistics.median(s.weight for s in sources) if sources else 0.0


def add_liked_sources(sources: list[Source], liked: list[dict]) -> list[Source]:
    """Liked recommendations act as extra sources, weighted at the median source weight."""
    if not sources:
        return list(sources)
    boost = median_weight(sources)
    known = {s.key for s in sources}
    extra = [Source(i["key"], i["name"], boost) for i in liked if i["key"] not in known]
    return list(sources) + extra


def dislike_sources(disliked: list[dict], sources: list[Source]) -> list[Source]:
    """Disliked artists push their similar artists down, at the median source weight."""
    boost = median_weight(sources)
    return [Source(i["key"], i["name"], boost) for i in disliked]


def score_candidates(
    sources: list[Source],
    similar_by_source: dict[str, list[dict]],
    known_keys: set[str],
    excluded_keys: set[str],
    negatives: list[Source] = (),
) -> list[dict]:
    """Rank artists the user does not know yet.

    similar_by_source maps a source key to [{"name", "match"}] (match 0-1).
    known_keys: artists already in the library or already listened to.
    excluded_keys: dismissed and disliked artists, never suggested.
    negatives: disliked artists whose similar artists lose points.
    Returns [{"key", "name", "score", "reasons"}], best first.
    """
    scores: dict[str, dict] = {}
    for src in sources:
        for item in similar_by_source.get(src.key, []):
            key = normalise(item.get("name", ""))
            if not key or key == src.key or key in known_keys or key in excluded_keys:
                continue
            entry = scores.setdefault(
                key, {"key": key, "name": item["name"], "score": 0.0, "reasons": []}
            )
            entry["score"] += src.weight * float(item.get("match", 0.0))
            if src.name not in entry["reasons"]:
                entry["reasons"].append(src.name)

    for neg in negatives:
        for item in similar_by_source.get(neg.key, []):
            key = normalise(item.get("name", ""))
            if key in scores:
                scores[key]["score"] -= neg.weight * float(item.get("match", 0.0))

    ranked = [e for e in scores.values() if e["score"] > 0]
    ranked.sort(key=lambda e: (-e["score"], e["name"].casefold()))
    for entry in ranked:
        entry["score"] = round(entry["score"], 4)
    return ranked
