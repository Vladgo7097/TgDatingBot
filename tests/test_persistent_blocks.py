from store import Store
from telegram.user.handlers.profile import delete_user_data
from utilits.dt import utc_now

A, B = 960000000001, 960000000002


def make(uid):
    Store.user.create(
        user_id=uid, name=str(uid), age=30, city="X", sex=False,
        text="t", is_approved=True, moderation_status="approved",
        is_enabled=True, profile_version=1, consent_version=1,
        expire_subscription_date=utc_now(),
    )


def test_block_survives_profile_deletion():
    try:
        make(A)
        make(B)
        assert Store.block.block(A, B) is True

        delete_user_data(A)
        make(A)  # тот же Telegram ID, новая анкета

        assert Store.block.is_blocked(A, B) is True
        assert B in Store.block.related_ids(A)
        assert B in Store.block.blocked_by_user(A)
    finally:
        delete_user_data(A)
        delete_user_data(B)
        Store.block.unblock(A, B)


def test_unblock_removes_persistent_block():
    try:
        make(A)
        make(B)
        Store.block.block(A, B)
        assert Store.block.unblock(A, B) is True
        assert Store.block.is_blocked(A, B) is False
    finally:
        delete_user_data(A)
        delete_user_data(B)


def test_incoming_likes_hide_persistently_blocked_user():
    try:
        make(A)
        make(B)
        Store.swipe.create(
            user_id=A, target_user_id=B, target_version=1,
            action=1, target_consent_version=1,
        )
        assert any(
            s.user_id == A
            for s in Store.swipe.incoming_like_candidates(B)
        )

        Store.block.block(A, B)
        delete_user_data(A)
        make(A)
        Store.swipe.create(
            user_id=A, target_user_id=B, target_version=1,
            action=1, target_consent_version=1,
        )

        assert all(
            s.user_id != A
            for s in Store.swipe.incoming_like_candidates(B)
        )
    finally:
        delete_user_data(A)
        delete_user_data(B)
        Store.block.unblock(A, B)


def test_mutual_blocks_are_independent_and_listing_is_outgoing():
    try:
        make(A)
        make(B)
        assert Store.block.block(A, B)
        assert A not in Store.block.blocked_by_user(B)
        assert Store.block.block(B, A)
        assert Store.block.unblock(A, B)
        assert Store.block.is_blocked(A, B)
        assert A in Store.block.blocked_by_user(B)
        assert B not in Store.block.blocked_by_user(A)
    finally:
        Store.block.unblock(A, B)
        Store.block.unblock(B, A)
        delete_user_data(A)
        delete_user_data(B)
