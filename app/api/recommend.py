from flask import g, request
from flask_restful import Resource
from sqlalchemy import desc

from app.models import db
from app.models.recommend import RECOMMENDATION_STATUSES, Recommendation
from app.services import recommend
from app.utility import auth_required, config

ACTIONS = {"like": "liked", "dislike": "disliked", "dismiss": "dismissed"}


class RecommendationList(Resource):
    @auth_required
    def get(self):
        status = request.args.get("status", "new")
        if status not in RECOMMENDATION_STATUSES:
            return {"error": "Unknown status"}, 400
        rows = (
            Recommendation.query.filter_by(user_id=g.current_user.id, status=status)
            .order_by(desc(Recommendation.score), Recommendation.name)
            .limit(200)
            .all()
        )
        return {"items": [recommend.serialize(r) for r in rows], "status": recommend.status_for(g.current_user.id)}


class RecommendationRefresh(Resource):
    @auth_required
    def post(self):
        """Rebuild your recommendations now. Can take a while on a first run (Last.fm lookups)."""
        try:
            return recommend.run_refresh(g.current_user.id, config.LASTFM_API_KEY)
        except recommend.RecommendError as exc:
            return {"error": str(exc)}, 400


class RecommendationAction(Resource):
    @auth_required
    def post(self, rec_id, action):
        status = ACTIONS.get(action)
        if status is None:
            return {"error": "Unknown action"}, 404
        rec = Recommendation.query.filter_by(id=rec_id, user_id=g.current_user.id).first()
        if rec is None:  # other users' recommendations look missing
            return {"error": "Recommendation not found"}, 404
        rec.status = status
        db.session.commit()
        return recommend.serialize(rec)
