import uuid

import pytest

from app.models import db
from app.models.music import Artist, ListeningHistory, Song
from app.models.recommend import Recommendation
from app.models.server import MediaServer, ServerTrack
from app.services import lastfm, recommender
from app.services import recommend as svc
from app.utility import config

LASTFM_TABLE = {
    "Radiohead": [{"name": "Thom Yorke", "match": 0.9}, {"name": "Muse", "match": 0.6}],
    "Portishead": [{"name": "Massive Attack", "match": 0.8}, {"name": "Muse", "match": 0.4}],
    "Muse": [{"name": "Radiohead", "match": 0.7}],
    "Burial": [{"name": "Massive Attack", "match": 0.9}],
}


class FakeLastFM:
    def __init__(self, table):
        self.table = table
        self.calls = []

    def __call__(self, artist, api_key, limit=30):
        self.calls.append(artist)
        return self.table.get(artist, [])


@pytest.fixture()
def lastfm_fake(monkeypatch):
    fake = FakeLastFM(LASTFM_TABLE)
    monkeypatch.setattr(lastfm, "similar_artists", fake)
    monkeypatch.setattr(config, "LASTFM_API_KEY", "test-key")
    return fake


def add_listens(user, artist_name, count):
    artist = Artist.query.filter_by(name=artist_name).first() or Artist(name=artist_name)
    db.session.add(artist)
    db.session.flush()
    song = Song(mbid=str(uuid.uuid4()), title=f"{artist_name} song", artist_id=artist.id)
    db.session.add(song)
    db.session.flush()
    for _ in range(count):
        db.session.add(ListeningHistory(user_id=user.id, song_id=song.id))
    db.session.commit()


def names(items):
    return [i["name"] for i in items]


# --- pure scoring -------------------------------------------------------------


def test_weight_is_log_of_count_and_top_sources_are_ordered():
    assert recommender.source_weight(0) == 0
    srcs = recommender.top_sources(
        [{"key": "a", "name": "A", "count": 1}, {"key": "b", "name": "B", "count": 9}], top_n=1
    )
    assert [s.name for s in srcs] == ["B"]


def test_dislike_pushes_similar_artists_down():
    sources = [recommender.Source("a", "A", 1.0)]
    similar = {
        "a": [{"name": "X", "match": 0.5}, {"name": "Y", "match": 0.5}],
        "bad": [{"name": "X", "match": 1.0}],
    }
    negatives = [recommender.Source("bad", "Bad", 1.0)]
    ranked = recommender.score_candidates(sources, similar, set(), set(), negatives)
    assert [c["name"] for c in ranked] == ["Y"]


def test_known_and_excluded_artists_are_never_candidates():
    sources = [recommender.Source("a", "A", 1.0)]
    similar = {"a": [{"name": "Known", "match": 1}, {"name": "Gone", "match": 1}, {"name": "New", "match": 0.1}]}
    ranked = recommender.score_candidates(sources, similar, {"known"}, {"gone"})
    assert names(ranked) == ["New"]


# --- refresh ------------------------------------------------------------------


def test_refresh_uses_listens_and_skips_known_artists(app, make_user, lastfm_fake):
    user = make_user("ana")
    add_listens(user, "Radiohead", 3)
    add_listens(user, "Portishead", 1)

    result = svc.refresh_for_user(user.id, "test-key")

    recs = Recommendation.query.filter_by(user_id=user.id, status="new").order_by(Recommendation.score.desc()).all()
    assert [r.name for r in recs] == ["Thom Yorke", "Muse", "Massive Attack"]
    assert "Radiohead" not in [r.name for r in recs]  # already listened to
    assert recs[1].reasons and "Radiohead" in recs[1].reasons  # Muse: because of both artists
    assert result["new"] == 3


def test_library_only_user_is_seeded_from_server_tracks(app, make_user, lastfm_fake):
    user = make_user("ben")
    server = MediaServer(user_id=user.id, kind="navidrome", name="home", base_url="http://nd", secret="x")
    db.session.add(server)
    db.session.flush()
    for i in range(4):
        db.session.add(ServerTrack(server_id=server.id, remote_id=str(i), title=f"t{i}", artist="Radiohead"))
    db.session.commit()

    svc.refresh_for_user(user.id, "test-key")
    assert "Thom Yorke" in [r.name for r in Recommendation.query.filter_by(user_id=user.id).all()]


def test_second_refresh_uses_the_cache(app, make_user, lastfm_fake):
    user = make_user("cy")
    add_listens(user, "Radiohead", 2)
    svc.refresh_for_user(user.id, "test-key")
    first = len(lastfm_fake.calls)
    svc.refresh_for_user(user.id, "test-key")
    assert len(lastfm_fake.calls) == first


def test_missing_key_or_empty_profile_are_clear_errors(app, make_user, lastfm_fake):
    user = make_user("dee")
    with pytest.raises(svc.RecommendError, match="LASTFM_API_KEY"):
        svc.refresh_for_user(user.id, None)
    with pytest.raises(svc.RecommendError, match="Nothing to base"):
        svc.refresh_for_user(user.id, "test-key")


# --- feedback and API ---------------------------------------------------------


def test_dismissed_stays_gone_and_liked_survives(client, app, make_user, auth, lastfm_fake):
    user = make_user("eli")
    add_listens(user, "Radiohead", 3)
    add_listens(user, "Portishead", 1)
    headers = auth(user)

    assert client.post("/api/v1/recommendations/refresh", headers=headers).status_code == 200
    items = client.get("/api/v1/recommendations", headers=headers).get_json()["items"]
    thom = next(i for i in items if i["name"] == "Thom Yorke")
    massive = next(i for i in items if i["name"] == "Massive Attack")

    assert client.post(f"/api/v1/recommendations/{thom['id']}/dismiss", headers=headers).status_code == 200
    assert client.post(f"/api/v1/recommendations/{massive['id']}/like", headers=headers).status_code == 200

    client.post("/api/v1/recommendations/refresh", headers=headers)
    new = [i["name"] for i in client.get("/api/v1/recommendations", headers=headers).get_json()["items"]]
    liked = client.get("/api/v1/recommendations?status=liked", headers=headers).get_json()["items"]
    assert "Thom Yorke" not in new
    assert names(liked) == ["Massive Attack"]


def test_disliked_artist_drags_down_its_similar_artists(client, app, make_user, auth, lastfm_fake):
    user = make_user("fay")
    add_listens(user, "Radiohead", 3)
    add_listens(user, "Portishead", 1)
    db.session.add(Recommendation(user_id=user.id, key="burial", name="Burial", score=0, status="disliked"))
    db.session.commit()

    svc.refresh_for_user(user.id, "test-key")
    new = [r.name for r in Recommendation.query.filter_by(user_id=user.id, status="new").all()]
    assert "Massive Attack" not in new  # pushed below zero by the dislike
    assert "Burial" in lastfm_fake.calls  # disliked artists are looked up as negative sources


def test_other_users_recommendations_look_missing(client, app, make_user, auth, lastfm_fake):
    owner = make_user("gus")
    other = make_user("hal")
    add_listens(owner, "Radiohead", 2)
    svc.refresh_for_user(owner.id, "test-key")
    rec = Recommendation.query.filter_by(user_id=owner.id).first()

    res = client.post(f"/api/v1/recommendations/{rec.id}/like", headers=auth(other))
    assert res.status_code == 404
    assert rec.status == "new"
    assert client.get("/api/v1/recommendations", headers=auth(other)).get_json()["items"] == []


def test_recommendations_need_login_and_valid_input(client, app, make_user, auth):
    user = make_user("ivy")
    assert client.get("/api/v1/recommendations").status_code == 401
    assert client.get("/api/v1/recommendations?status=bogus", headers=auth(user)).status_code == 400
    assert client.post(f"/api/v1/recommendations/1/explode", headers=auth(user)).status_code == 404


def test_refresh_endpoint_reports_missing_key(client, app, make_user, auth, monkeypatch):
    user = make_user("jo")
    monkeypatch.setattr(config, "LASTFM_API_KEY", "")
    res = client.post("/api/v1/recommendations/refresh", headers=auth(user))
    assert res.status_code == 400
    assert "LASTFM_API_KEY" in res.get_json()["error"]


# --- Last.fm client -----------------------------------------------------------


class Resp:
    def __init__(self, payload, status=200):
        self._payload, self.status_code = payload, status

    def json(self):
        return self._payload


def test_lastfm_parses_results_and_handles_unknown_artists(monkeypatch):
    monkeypatch.setattr(lastfm, "_throttle", lambda: None)
    monkeypatch.setattr(lastfm, "_get", lambda params: Resp({"similarartists": {"artist": [
        {"name": "Muse", "match": "0.75"}, {"name": "Over", "match": 9}]}}))
    assert lastfm.similar_artists("Radiohead", "k") == [{"name": "Muse", "match": 0.75}, {"name": "Over", "match": 1.0}]

    monkeypatch.setattr(lastfm, "_get", lambda params: Resp({"error": 6, "message": "not found"}))
    assert lastfm.similar_artists("Nobody", "k") == []

    monkeypatch.setattr(lastfm, "_get", lambda params: Resp({"error": 10}))
    assert lastfm.similar_artists("Radiohead", "k") is None  # bad key etc: do not cache


# --- worker job and status ----------------------------------------------------


def test_worker_refreshes_each_user_once_a_day(app, make_user, lastfm_fake):
    from datetime import timedelta

    from app.models import utcnow

    user = make_user("kit")
    add_listens(user, "Radiohead", 2)
    now = utcnow()
    assert svc.refresh_due(now) == 1
    assert svc.refresh_due(now + timedelta(hours=1)) == 0
    assert svc.refresh_due(now + timedelta(hours=25)) == 1


def test_worker_does_nothing_without_a_key(app, make_user, lastfm_fake, monkeypatch):
    user = make_user("lou")
    add_listens(user, "Radiohead", 2)
    monkeypatch.setattr(config, "LASTFM_API_KEY", "")
    assert svc.refresh_due() == 0
    assert lastfm_fake.calls == []


def test_failed_refresh_is_recorded_and_shown(client, app, make_user, auth, lastfm_fake):
    user = make_user("max")
    db.session.add(MediaServer(user_id=user.id, kind="navidrome", name="empty", base_url="http://nd", secret="x"))
    db.session.commit()  # connected, but no tracks yet: nothing to base recommendations on

    svc.refresh_due()
    data = client.get("/api/v1/recommendations", headers=auth(user)).get_json()
    assert data["status"]["error"].startswith("Nothing to base")
    assert data["status"]["refreshed_at"] is None


def test_successful_refresh_updates_status(client, app, make_user, auth, lastfm_fake):
    user = make_user("nia")
    add_listens(user, "Radiohead", 2)
    headers = auth(user)
    client.post("/api/v1/recommendations/refresh", headers=headers)
    status = client.get("/api/v1/recommendations", headers=headers).get_json()["status"]
    assert status["error"] is None
    assert status["refreshed_at"] is not None
    assert status["configured"] is True


def test_recommendations_page_is_served(client):
    assert client.get("/recommendations").status_code == 200
