from app.models import db, utcnow

RECOMMENDATION_STATUSES = ("new", "liked", "disliked", "dismissed")


class Recommendation(db.Model):
    """One artist suggested to one user. `key` is the normalised artist name."""

    __tablename__ = "recommendations"
    __table_args__ = (
        db.UniqueConstraint("user_id", "key", name="uq_recommendation_user_key"),
        db.CheckConstraint(
            "status IN ('new', 'liked', 'disliked', 'dismissed')", name="ck_recommendation_status"
        ),
        db.CheckConstraint("source IN ('recommendation', 'onboarding')", name="ck_recommendation_source"),
    )

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    key = db.Column(db.String(300), nullable=False)
    name = db.Column(db.String(300), nullable=False)
    score = db.Column(db.Float, nullable=False, default=0.0)
    reasons = db.Column(db.Text, nullable=False, default="[]")  # JSON list of artist names
    status = db.Column(db.String(12), nullable=False, default="new")
    # 'recommendation' (from the suggestions) or 'onboarding' (rated in the Teach WAYL page).
    source = db.Column(db.String(16), nullable=False, default="recommendation", server_default="recommendation")
    created_at = db.Column(db.DateTime, default=utcnow)
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow)


class RecommendationRun(db.Model):
    """When a user's recommendations were last rebuilt, and the last error if it failed."""

    __tablename__ = "recommendation_runs"

    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), primary_key=True)
    attempted_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    refreshed_at = db.Column(db.DateTime, nullable=True)  # last successful rebuild
    error = db.Column(db.String(500), nullable=True)


class SimilarArtistCache(db.Model):
    """Last.fm similar artists, shared by all users. similar_key "" means "Last.fm had none"."""

    __tablename__ = "similar_artist_cache"

    source_key = db.Column(db.String(300), primary_key=True)
    similar_key = db.Column(db.String(300), primary_key=True)
    source_name = db.Column(db.String(300), nullable=False, default="")
    similar_name = db.Column(db.String(300), nullable=False, default="")
    match = db.Column(db.Float, nullable=False, default=0.0)
    fetched_at = db.Column(db.DateTime, nullable=False, default=utcnow)
