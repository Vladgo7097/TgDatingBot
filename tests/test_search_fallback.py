from store import Store
from store.elastic import matcher
from telegram.user.handlers.profile import delete_user_data
from utilits.dt import utc_now

VIEWER, CANDIDATE = 930000000001, 930000000002


def make(uid, sex):
    Store.user.create(
        user_id=uid, name=str(uid), age=30, city="FALLBACKCITY", sex=sex,
        find_sex="male" if uid == VIEWER else "female",
        text="fallback", is_approved=True, moderation_status="approved",
        is_enabled=True, profile_version=1, consent_version=1,
        expire_subscription_date=utc_now(),
    )


def test_db_fallback_when_es_has_no_candidates():
    try:
        make(VIEWER, False)
        make(CANDIDATE, True)
        found = matcher.find_next_profile(VIEWER)
        assert found is not None
        assert found.user_id != VIEWER
    finally:
        delete_user_data(VIEWER)
        delete_user_data(CANDIDATE)


def test_db_fallback_respects_preferred_sex():
    viewer_id = 930000000003
    male_id = 930000000004
    female_id = 930000000005
    try:
        make(viewer_id, False)
        make(male_id, True)
        make(female_id, False)
        Store.user.update(
            Store.user.get_by_user_id(viewer_id).id, find_sex="male"
        )
        Store.user.update(Store.user.get_by_user_id(male_id).id, sex=True)
        Store.user.update(Store.user.get_by_user_id(female_id).id, sex=False)

        found = matcher.find_next_profile(viewer_id)
        assert found is not None
        assert bool(found.sex) is True
    finally:
        for uid in (viewer_id, male_id, female_id):
            delete_user_data(uid)


def test_db_fallback_when_es_raises(monkeypatch):
    try:
        make(VIEWER, False)
        make(CANDIDATE, True)

        def broken(*args, **kwargs):
            raise RuntimeError("ES down")

        monkeypatch.setattr(matcher, "_search_with_age_range", broken)
        found = matcher.find_next_profile(VIEWER)
        assert found is not None
        assert found.user_id != VIEWER
    finally:
        delete_user_data(VIEWER)
        delete_user_data(CANDIDATE)
