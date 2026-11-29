from tests.test_recommend import add_listens, lastfm_fake  # noqa: F401 (fixture)


def test_cards_are_known_artists_most_played_first(client, app, make_user, auth):
    user = make_user("una")
    add_listens(user, "Radiohead", 5)
    add_listens(user, "Portishead", 2)
    data = client.get("/api/v1/onboarding/cards", headers=auth(user)).get_json()
    assert [c["name"] for c in data["items"]] == ["Radiohead", "Portishead"]
    assert data["items"][0]["key"] == "radiohead"
    assert data["remaining"] == 2


def test_swiping_removes_the_card_and_stores_the_feedback(client, app, make_user, auth):
    user = make_user("vic")
    add_listens(user, "Radiohead", 3)
    add_listens(user, "Portishead", 1)
    headers = auth(user)

    res = client.post("/api/v1/onboarding/swipe", json={"key": "radiohead", "action": "like"}, headers=headers)
    assert res.status_code == 200 and res.get_json() == {"key": "radiohead", "status": "liked"}
    client.post("/api/v1/onboarding/swipe", json={"key": "portishead", "action": "dislike"}, headers=headers)

    data = client.get("/api/v1/onboarding/cards", headers=headers).get_json()
    assert data["items"] == [] and data["remaining"] == 0
    liked = client.get("/api/v1/recommendations?status=liked", headers=headers).get_json()["items"]
    assert liked == []  # rated in onboarding: kept out of the suggestions' Liked tab
    taste = client.get("/api/v1/recommendations?status=taste", headers=headers).get_json()["items"]
    assert sorted((i["name"], i["status"]) for i in taste) == [("Portishead", "disliked"), ("Radiohead", "liked")]
    assert all(i["source"] == "onboarding" for i in taste)


def test_swipe_can_change_an_earlier_answer(client, app, make_user, auth):
    user = make_user("wes")
    add_listens(user, "Radiohead", 1)
    headers = auth(user)
    client.post("/api/v1/onboarding/swipe", json={"key": "radiohead", "action": "dismiss"}, headers=headers)
    client.post("/api/v1/onboarding/swipe", json={"key": "radiohead", "action": "like"}, headers=headers)
    taste = client.get("/api/v1/recommendations?status=taste", headers=headers).get_json()["items"]
    assert [(i["name"], i["status"]) for i in taste] == [("Radiohead", "liked")]


def test_bad_swipes_are_rejected(client, app, make_user, auth):
    user = make_user("xan")
    add_listens(user, "Radiohead", 1)
    headers = auth(user)
    assert client.post("/api/v1/onboarding/swipe", json={"key": "radiohead", "action": "love"}, headers=headers).status_code == 400
    assert client.post("/api/v1/onboarding/swipe", json={"key": "nobody", "action": "like"}, headers=headers).status_code == 404
    assert client.post("/api/v1/onboarding/swipe", json={"key": "radiohead", "action": "like"}).status_code == 401


def test_swipes_only_affect_their_own_user(client, app, make_user, auth):
    first = make_user("yul")
    second = make_user("zoe")
    add_listens(first, "Radiohead", 2)
    add_listens(second, "Radiohead", 2)
    client.post("/api/v1/onboarding/swipe", json={"key": "radiohead", "action": "like"}, headers=auth(first))
    data = client.get("/api/v1/onboarding/cards", headers=auth(second)).get_json()
    assert [c["name"] for c in data["items"]] == ["Radiohead"]


def test_onboarding_page_is_served(client):
    assert client.get("/onboarding").status_code == 200


def test_taste_and_suggestion_lists_do_not_mix(client, app, make_user, auth, lastfm_fake):
    from app.models import db
    from app.models.recommend import Recommendation

    user = make_user("tia")
    add_listens(user, "Radiohead", 3)
    add_listens(user, "Portishead", 1)
    headers = auth(user)
    client.post("/api/v1/recommendations/refresh", headers=headers)
    thom = Recommendation.query.filter_by(user_id=user.id, key="thom yorke").first()
    client.post(f"/api/v1/recommendations/{thom.id}/like", headers=headers)
    client.post("/api/v1/onboarding/swipe", json={"key": "radiohead", "action": "like"}, headers=headers)

    liked = client.get("/api/v1/recommendations?status=liked", headers=headers).get_json()["items"]
    assert [i["name"] for i in liked] == ["Thom Yorke"]
    assert liked[0]["source"] == "recommendation"
    taste = client.get("/api/v1/recommendations?status=taste", headers=headers).get_json()["items"]
    assert [i["name"] for i in taste] == ["Radiohead"]
    db.session.rollback()


def test_rated_artists_still_count_as_sources(client, app, make_user, auth, lastfm_fake):
    from app.models.recommend import Recommendation

    user = make_user("uma")
    add_listens(user, "Radiohead", 3)
    add_listens(user, "Portishead", 1)
    headers = auth(user)
    client.post("/api/v1/onboarding/swipe", json={"key": "portishead", "action": "like"}, headers=headers)
    client.post("/api/v1/recommendations/refresh", headers=headers)
    rec = Recommendation.query.filter_by(user_id=user.id, key="massive attack").first()
    assert "Portishead" in rec.reasons  # the artist rated in onboarding still feeds the suggestions
