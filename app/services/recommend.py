"""Recommendations for one WAYL user.

Profile: the user's top artists by listens (or by library tracks if they have no listens yet).
Candidates: Last.fm similar artists of those, cached for 30 days and shared by everyone.
Ranking: app/services/recommender.py. Results are stored per user.
"""

from __future__ import annotations

import json
from datetime import timedelta

from sqlalchemy import func

from app.models import db, utcnow
from app.models.music import Artist, ListeningHistory, Song
import logging

from app.models.recommend import Recommendation, RecommendationRun, SimilarArtistCache
from app.models.server import MediaServer, ServerTrack
from app.services import lastfm, recommender
from app.services.recommender import normalise
from app.utility import config

CACHE_DAYS = 30
SIMILAR_LIMIT = 30
RECOMMENDATION_LIMIT = 100
NO_RESULTS = ""
RECOMMEND_INTERVAL_HOURS = 24  # the worker rebuilds each user's recommendations this often

log = logging.getLogger(__name__)


class RecommendError(Exception):
    """A user-facing problem (not configured, nothing to base recommendations on)."""


def _counts_from_listens(user_id: int) -> dict[str, dict]:
    rows = (
        db.session.query(Artist.name, func.count(ListeningHistory.id))
        .join(Song, Song.artist_id == Artist.id)
        .join(ListeningHistory, ListeningHistory.song_id == Song.id)
        .filter(ListeningHistory.user_id == user_id)
        .group_by(Artist.id, Artist.name)
        .all()
    )
    out: dict[str, dict] = {}
    for name, count in rows:
        key = normalise(name)
        entry = out.setdefault(key, {"key": key, "name": name, "count": 0})
        entry["count"] += count
    return out


def _counts_from_library(user_id: int) -> dict[str, dict]:
    rows = (
        db.session.query(ServerTrack.artist, func.count(ServerTrack.id))
        .join(MediaServer, MediaServer.id == ServerTrack.server_id)
        .filter(MediaServer.user_id == user_id)
        .group_by(ServerTrack.artist)
        .all()
    )
    out: dict[str, dict] = {}
    for name, count in rows:
        key = normalise(name)
        entry = out.setdefault(key, {"key": key, "name": name, "count": 0})
        entry["count"] += count
    return out


def known_artists(user_id: int) -> dict[str, dict]:
    """Artists the user has in their library or has listened to: {key: {key, name, count}}."""
    listens = _counts_from_listens(user_id)
    library = _counts_from_library(user_id)
    merged = dict(library)
    for key, entry in listens.items():
        merged[key] = {"key": key, "name": entry["name"], "count": entry["count"] + library.get(key, {}).get("count", 0)}
    return merged


def build_profile(user_id: int):
    """Return (sources, known_keys). Known = in the library or listened to."""
    listens = _counts_from_listens(user_id)
    library = _counts_from_library(user_id)
    known = set(listens) | set(library)
    base = listens if listens else library  # listens are the better signal when present
    return recommender.top_sources(list(base.values()), top_n=config.RECOMMEND_TOP_N), known


def _cached_similar(source_key: str, now) -> list[dict] | None:
    cutoff = now - timedelta(days=CACHE_DAYS)
    rows = SimilarArtistCache.query.filter(
        SimilarArtistCache.source_key == source_key,
        SimilarArtistCache.fetched_at >= cutoff,
    ).all()
    if not rows:
        return None
    return [{"name": r.similar_name, "match": r.match} for r in rows if r.similar_key != NO_RESULTS]


def _store_similar(source: recommender.Source, items: list[dict], now) -> None:
    SimilarArtistCache.query.filter_by(source_key=source.key).delete()
    seen = set()
    for item in items:
        key = normalise(item["name"])
        if not key or key in seen:
            continue
        seen.add(key)
        db.session.add(SimilarArtistCache(
            source_key=source.key, similar_key=key, source_name=source.name,
            similar_name=item["name"], match=float(item["match"]), fetched_at=now,
        ))
    if not seen:  # remember "nothing found" so we don't ask again every time
        db.session.add(SimilarArtistCache(
            source_key=source.key, similar_key=NO_RESULTS, source_name=source.name,
            similar_name="", match=0.0, fetched_at=now,
        ))


def _similar_for(source: recommender.Source, api_key: str, now) -> list[dict]:
    cached = _cached_similar(source.key, now)
    if cached is not None:
        return cached
    result = lastfm.similar_artists(source.name, api_key, limit=SIMILAR_LIMIT)
    if result is None:  # temporary error: skip, do not cache
        return []
    _store_similar(source, result, now)
    return result


def _save(user_id: int, ranked: list[dict], now) -> None:
    rows = {r.key: r for r in Recommendation.query.filter_by(user_id=user_id).all()}

    fresh = []
    for c in ranked:
        row = rows.get(c["key"])
        if row is not None and row.status == "liked":
            row.name, row.score, row.reasons = c["name"], c["score"], json.dumps(c["reasons"])
            continue
        if row is not None and row.status != "new":  # dismissed / disliked: never back
            continue
        fresh.append(c)
    fresh = fresh[:RECOMMENDATION_LIMIT]

    keep = set()
    for c in fresh:
        row = rows.get(c["key"])
        if row is None:
            row = Recommendation(user_id=user_id, key=c["key"], name=c["name"], status="new")
            db.session.add(row)
            rows[c["key"]] = row
        row.name, row.score, row.reasons = c["name"], c["score"], json.dumps(c["reasons"])
        row.created_at = row.created_at or now
        keep.add(c["key"])

    for key, row in rows.items():
        if row.status == "new" and key not in keep:
            db.session.delete(row)


def refresh_for_user(user_id: int, api_key: str | None, now=None) -> dict:
    """Rebuild this user's new recommendations. Raises RecommendError for user-facing problems."""
    if not api_key:
        raise RecommendError("Recommendations are not configured on this server (LASTFM_API_KEY is not set)")
    now = now or utcnow()

    sources, known = build_profile(user_id)
    if not sources:
        raise RecommendError("Nothing to base recommendations on yet: connect a music server or log some listens")

    liked = _items(user_id, "liked")
    disliked = _items(user_id, "disliked")
    dismissed = {i["key"] for i in _items(user_id, "dismissed")}

    positives = recommender.add_liked_sources(sources, liked)
    negatives = recommender.dislike_sources(disliked, sources)
    excluded = dismissed | {i["key"] for i in disliked}

    similar = {}
    for src in positives + negatives:
        similar[src.key] = _similar_for(src, api_key, now)

    ranked = recommender.score_candidates(positives, similar, known, excluded, negatives)
    _save(user_id, ranked, now)
    db.session.commit()

    new_count = Recommendation.query.filter_by(user_id=user_id, status="new").count()
    return {"sources": len(positives), "candidates": len(ranked), "new": new_count}


def _items(user_id: int, status: str) -> list[dict]:
    return [
        {"key": r.key, "name": r.name}
        for r in Recommendation.query.filter_by(user_id=user_id, status=status).all()
    ]


def serialize(rec: Recommendation) -> dict:
    from app.utility import iso

    return {
        "id": rec.id,
        "name": rec.name,
        "source": rec.source,
        "score": rec.score,
        "reasons": json.loads(rec.reasons or "[]"),
        "status": rec.status,
        "created_at": iso(rec.created_at),
    }


def run_refresh(user_id: int, api_key: str | None, now=None) -> dict:
    """refresh_for_user + record when it ran and whether it worked. Used by the API and the worker."""
    now = now or utcnow()
    try:
        result = refresh_for_user(user_id, api_key, now)
    except RecommendError as exc:
        db.session.rollback()
        _record_run(user_id, now, error=str(exc))
        raise
    except Exception:
        db.session.rollback()
        log.exception("Recommendation refresh failed for user %s", user_id)
        _record_run(user_id, now, error="Refresh failed. Check the server log.")
        raise RecommendError("Refresh failed. Check the server log.") from None
    _record_run(user_id, now, error=None, refreshed=True)
    return result


def _record_run(user_id: int, now, error: str | None, refreshed: bool = False) -> None:
    run = db.session.get(RecommendationRun, user_id)
    if run is None:
        run = RecommendationRun(user_id=user_id)
        db.session.add(run)
    run.attempted_at = now
    run.error = error
    if refreshed:
        run.refreshed_at = now
    db.session.commit()


def users_with_data() -> list[int]:
    """Users who have listens or a connected media server (the only ones worth refreshing)."""
    listeners = db.session.query(ListeningHistory.user_id).distinct()
    servers = db.session.query(MediaServer.user_id).distinct()
    return sorted({uid for (uid,) in listeners.union(servers).all()})


def refresh_due(now=None, interval_hours: float = RECOMMEND_INTERVAL_HOURS) -> int:
    """Worker job: rebuild recommendations for users whose last attempt is older than the interval.
    Returns how many users were processed. Does nothing without a Last.fm key."""
    if not config.LASTFM_API_KEY:
        return 0
    now = now or utcnow()
    cutoff = now - timedelta(hours=interval_hours)
    processed = 0
    for user_id in users_with_data():
        run = db.session.get(RecommendationRun, user_id)
        if run is not None and run.attempted_at > cutoff:
            continue
        try:
            run_refresh(user_id, config.LASTFM_API_KEY, now)
        except RecommendError:
            pass  # already recorded on the run
        processed += 1
    return processed


def status_for(user_id: int) -> dict:
    """What the page needs to explain the state of recommendations."""
    from app.utility import iso

    run = db.session.get(RecommendationRun, user_id)
    return {
        "configured": bool(config.LASTFM_API_KEY),
        "refreshed_at": iso(run.refreshed_at) if run and run.refreshed_at else None,
        "error": run.error if run else None,
    }
