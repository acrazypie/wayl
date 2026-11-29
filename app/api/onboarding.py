"""Swipe onboarding: rate artists you already know, to teach the recommender your taste.

A swipe is stored the same way as feedback on a recommendation (liked / disliked / dismissed),
so it works as a signal immediately: liked artists become sources, disliked artists push their
similar artists down, dismissed artists are never suggested.
"""

from flask import g, request
from flask_restful import Resource

from app.models import db
from app.models.recommend import Recommendation
from app.services import recommend
from app.services.recommender import normalise
from app.utility import auth_required, int_arg, json_body

ACTIONS = {"like": "liked", "dislike": "disliked", "dismiss": "dismissed"}


class OnboardingCards(Resource):
    @auth_required
    def get(self):
        """Artists you know but haven't rated yet, most-played first."""
        user_id = g.current_user.id
        limit = int_arg("limit", 20, 1, 50)
        known = recommend.known_artists(user_id)
        rated = {r.key for r in Recommendation.query.filter_by(user_id=user_id).with_entities(Recommendation.key)}
        todo = sorted(
            (a for a in known.values() if a["key"] not in rated),
            key=lambda a: (-a["count"], a["name"].casefold()),
        )
        return {
            "items": [{"key": a["key"], "name": a["name"], "tracks": a["count"]} for a in todo[:limit]],
            "remaining": len(todo),
            "total": len(known),
        }


class OnboardingSwipe(Resource):
    @auth_required
    def post(self):
        body = json_body()
        status = ACTIONS.get(body.get("action"))
        if status is None:
            return {"error": "action must be like, dislike or dismiss"}, 400
        key = normalise(str(body.get("key") or ""))
        known = recommend.known_artists(g.current_user.id)
        if key not in known:
            return {"error": "Artist not in your library"}, 404

        user_id = g.current_user.id
        row = Recommendation.query.filter_by(user_id=user_id, key=key).first()
        if row is None:
            row = Recommendation(user_id=user_id, key=key, name=known[key]["name"], score=0.0)
            db.session.add(row)
        row.name = known[key]["name"]
        row.status = status
        row.source = "onboarding"
        db.session.commit()
        return {"key": key, "status": status}
