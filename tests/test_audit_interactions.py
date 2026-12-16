import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from sqlalchemy import create_engine, delete, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from telegram.admin.handlers import panel, participants, support
from telegram.user.handlers import complaints, likes, search
from telegram.utilits import contact_delivery as delivery
from telegram.utilits.send import _send_with_files
from utilits.dt import utc_now


def _callback(data="", *, chat_id=7, chat_type="private"):
    return SimpleNamespace(
        data=data, from_user=SimpleNamespace(id=7), answer=AsyncMock(), bot=AsyncMock(),
        message=SimpleNamespace(
            chat=SimpleNamespace(id=chat_id, type=chat_type), message_id=5,
            answer=AsyncMock(), edit_reply_markup=AsyncMock(),
        ),
    )


@pytest.mark.parametrize("handler", [panel.admin_panel, support.st_admin_reply])
def test_admin_group_entry_is_rejected_before_lookup(monkeypatch, handler):
    message = SimpleNamespace(
        chat=SimpleNamespace(id=-100, type="supergroup"), from_user=SimpleNamespace(id=7),
        bot=AsyncMock(), answer=AsyncMock(), reply_to_message=SimpleNamespace(message_id=5),
    )
    store = Mock()
    monkeypatch.setattr(support, "Store", store)
    monkeypatch.setattr(panel, "_is_super_admin", Mock(side_effect=AssertionError("private only")))
    if handler is support.st_admin_reply:
        with pytest.raises(SkipHandler):
            asyncio.run(handler(message, AsyncMock()))
    else:
        asyncio.run(handler(message))
    store.complaint.get_by_admin_message_id.assert_not_called()
    message.bot.send_message.assert_not_awaited()


def test_anonymous_admin_card_cannot_be_opened_in_group(monkeypatch):
    callback = _callback("admin:panel:participants:user:8", chat_id=-100, chat_type="group")
    store = Mock()
    monkeypatch.setattr(participants, "Store", store)
    asyncio.run(participants.participant_detail(callback, AsyncMock()))
    store.start.get_participant.assert_not_called()
    callback.bot.send_rich_message.assert_not_awaited()
    callback.message.answer.assert_not_awaited()


def test_admin_reply_still_skips_active_fsm(monkeypatch):
    callback = _callback()
    message = callback.message
    message.from_user = callback.from_user
    state = AsyncMock()
    state.get_state.return_value = "AdminComplaintStates:waiting_ban_message"
    with pytest.raises(SkipHandler):
        asyncio.run(support.st_admin_reply(message, state))


@pytest.mark.parametrize("action", ["like", "dislike"])
@pytest.mark.parametrize("valid_impression", [False, True])
def test_repeated_likes_reaction_does_not_reserve_next_view(monkeypatch, action, valid_impression):
    callback = _callback(f"user:likes:{action}:8" + (":old-impression" if valid_impression else ""))
    store = Mock()
    store.user.get_by_user_id.return_value = SimpleNamespace(profile_version=1, consent_version=1)
    monkeypatch.setattr(likes, "Store", store)
    register = Mock(return_value=(False, False, None))
    monkeypatch.setattr(likes, "register_swipe", register)
    next_card = AsyncMock()
    monkeypatch.setattr(likes, "_send_next_like", next_card)
    handler = likes.cb_like_from_likes if action == "like" else likes.cb_dislike_from_likes
    asyncio.run(handler(callback))
    next_card.assert_not_awaited()
    assert register.call_count == int(valid_impression)


def test_anonymous_match_fallback_has_consent_keyboard(monkeypatch):
    store = Mock()
    store.user.get_by_user_id.return_value = SimpleNamespace(is_anonymous=True)
    monkeypatch.setattr(search, "Store", store)
    monkeypatch.setattr(search, "send_rich_match", AsyncMock(side_effect=RuntimeError("unsupported")))
    bot = AsyncMock()
    asyncio.run(search._send_match_messages(bot, 7, 8, 41))
    assert bot.send_message.await_count == 2
    for call in bot.send_message.await_args_list:
        assert call.kwargs["protect_content"] is True
        assert call.kwargs["reply_markup"].inline_keyboard[0][0].callback_data == "user:match:reveal:41"


def test_likes_menu_reopens_pending_consent(monkeypatch):
    callback = _callback("user:main_menu:matches")
    monkeypatch.setattr(likes, "pending_reveal_matches", lambda user_id: [41])
    monkeypatch.setattr(likes, "_send_next_like", AsyncMock())
    asyncio.run(likes.cb_matches(callback))
    markup = callback.bot.send_message.await_args.kwargs["reply_markup"]
    assert markup.inline_keyboard[0][0].callback_data == "user:match:reveal:41"


def test_reveal_callback_retries_without_claiming_legacy_sent_flag(monkeypatch):
    callback = _callback("user:match:reveal:41")
    store = Mock()
    store.match.confirm_reveal.return_value = (True, 8)
    monkeypatch.setattr(likes, "Store", store)
    send = AsyncMock(return_value=False)
    monkeypatch.setattr(likes, "deliver_match_contacts", send)
    asyncio.run(likes.cb_match_reveal(callback))
    send.assert_awaited_once_with(callback.bot, 41)
    store.match.claim_contact_send.assert_not_called()
    callback.message.edit_reply_markup.assert_not_awaited()
    assert callback.message.answer.await_args.kwargs["reply_markup"].inline_keyboard[0][0].callback_data.endswith(":41")


@pytest.mark.parametrize("missing", ["author", "target", "raced_delete"])
def test_complaint_deleted_profiles_exit_fsm_cleanly(monkeypatch, missing):
    store = Mock()
    store.user.get_by_user_id.side_effect = lambda uid: None if (
        (missing == "author" and uid == 7) or (missing == "target" and uid == 8)
    ) else SimpleNamespace()
    store.complaint.count_recent_by_user.return_value = 0
    store.complaint.count_recent_by_target.return_value = 0
    if missing == "raced_delete":
        store.complaint.create.side_effect = IntegrityError("INSERT", {}, RuntimeError("foreign key"))
    monkeypatch.setattr(complaints, "Store", store)
    state = AsyncMock()
    state.get_data.return_value = {"complaint_target_user_id": 8, "complaint_type": 1}
    message = SimpleNamespace(text="Есть проблема", from_user=SimpleNamespace(id=7),
                              message_id=4, answer=AsyncMock())
    asyncio.run(complaints.st_complaint_message(message, state))
    state.clear.assert_awaited_once()
    if missing != "raced_delete":
        store.complaint.create.assert_not_called()


def test_support_without_profile_does_not_open_complaint_fsm(monkeypatch):
    store = Mock()
    store.user.get_by_user_id.return_value = None
    monkeypatch.setattr(complaints, "Store", store)
    state = AsyncMock()
    asyncio.run(complaints.cb_complaint(_callback(), state))
    state.clear.assert_awaited_once()
    state.set_state.assert_not_awaited()


@pytest.mark.parametrize("file_count", [0, 1, 11, 21])
def test_fallback_obeys_text_caption_album_limits_and_protection(tmp_path, file_count):
    paths = []
    for index in range(file_count):
        path = tmp_path / f"photo{index}.jpg"
        path.touch()
        paths.append(str(path))
    text = "😀" * 5000 + "Конец анкеты"
    markup = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="Лайк", callback_data="like")
    ]])
    bot = AsyncMock()
    asyncio.run(_send_with_files(bot, 7, text, markup, paths))
    reconstructed = "".join(call.kwargs["text"] for call in bot.send_message.await_args_list)
    assert reconstructed == text
    for call in bot.send_message.await_args_list:
        assert len(call.kwargs["text"].encode("utf-16-le")) // 2 <= 4096
        assert call.kwargs["protect_content"] is True
    assert bot.send_message.await_args.kwargs["reply_markup"] == markup
    for call in bot.send_media_group.await_args_list:
        assert 2 <= len(call.kwargs["media"]) <= 10
        assert call.kwargs["protect_content"] is True
    for call in bot.send_photo.await_args_list:
        assert "caption" not in call.kwargs
        assert call.kwargs["protect_content"] is True


@pytest.mark.parametrize("suffix", ["jpg", "mp4", "gif", "ogg", "mp3", "tgs", "pdf"])
def test_short_fallback_media_always_protected(tmp_path, suffix):
    path = tmp_path / f"media.{suffix}"
    path.touch()
    bot = AsyncMock()
    asyncio.run(_send_with_files(bot, 7, "Текст", file_paths=[str(path)]))
    sends = [call for call in bot.mock_calls if call[0].startswith("send_")]
    assert sends
    assert all(call.kwargs["protect_content"] for call in sends)


@pytest.fixture
def contact_store(monkeypatch, tmp_path):
    # Exercise the real conditional SQL claim, entirely outside application DB.
    engine = create_engine(f"sqlite:///{tmp_path / 'contacts.sqlite'}")
    delivery.ContactDeliveryTable.__table__.create(engine)
    delivery.ContactDeliveryEpochTable.__table__.create(engine)
    delivery.MatchTable.__table__.create(engine)
    for table in (delivery.UsersTable, delivery.BlockTable, delivery.PersistentBlockTable):
        table.__table__.create(engine)
    with Session(engine) as session:
        for uid in (7, 8):
            session.add(delivery.UsersTable(
                user_id=uid, name="Person", age=30, city="X", sex=False, text="test",
                is_approved=True, moderation_status="approved", profile_version=1,
                is_anonymous=True, expire_subscription_date=utc_now(),
            ))
        session.add(delivery.MatchTable(
            id=41, first_user_id=7, second_user_id=8, first_version=1, second_version=1,
            is_active=True, first_revealed=True, second_revealed=True, contact_sent=False,
        ))
        session.commit()

    def match_get(match_id):
        with Session(engine) as session:
            return session.get(delivery.MatchTable, match_id)

    users = {uid: SimpleNamespace(user_id=uid, profile_version=1, is_approved=True,
                                 moderation_status="approved", is_anonymous=True) for uid in (7, 8)}
    store = SimpleNamespace(
        engine=engine, match=SimpleNamespace(get=match_get),
        user=SimpleNamespace(get_by_user_id=users.get),
        block=SimpleNamespace(is_blocked=Mock(return_value=False)),
    )
    monkeypatch.setattr(delivery, "Store", store)
    monkeypatch.setattr(delivery, "observe", AsyncMock())
    yield store, users
    engine.dispose()


def test_contacts_retry_only_failed_recipient_and_periodic_worker_recovers(monkeypatch, contact_store):
    store, _ = contact_store
    attempts = []

    async def send(bot, recipient, target, match_id):
        attempts.append(recipient)
        if recipient == 8 and attempts.count(8) == 1:
            raise RuntimeError("network down")

    monkeypatch.setattr(delivery, "_send_contact", send)
    assert asyncio.run(delivery.deliver_match_contacts(AsyncMock(), 41)) is False
    assert [row.state for row in delivery._rows(41)] == ["sent", "pending"]
    assert store.match.get(41).contact_sent is False
    assert delivery._due_matches() == []
    with Session(store.engine) as session:
        session.execute(update(delivery.ContactDeliveryTable).values(retry_at=utc_now() - timedelta(seconds=1)))
        session.commit()
    monkeypatch.setattr(delivery, "_recover_unqueued", lambda: [])

    async def stop_worker(delay):
        raise asyncio.CancelledError

    monkeypatch.setattr(delivery.asyncio, "sleep", stop_worker)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(delivery.contact_delivery_worker(AsyncMock()))
    assert attempts == [7, 8, 8]
    assert store.match.get(41).contact_sent is True
    assert asyncio.run(delivery.deliver_match_contacts(AsyncMock(), 41)) is True
    assert attempts == [7, 8, 8]


def test_conditional_claim_is_exclusive_and_expired_lease_is_retryable(contact_store):
    store, _ = contact_store
    assert delivery._enqueue(41)
    row = delivery._rows(41)[0]
    with ThreadPoolExecutor(max_workers=6) as pool:
        claims = list(pool.map(lambda _: delivery._claim(row.id), range(6)))
    tokens = [token for token in claims if token]
    assert len(tokens) == 1
    assert delivery._claim(row.id, force_retry=True) is None
    with Session(store.engine) as session:
        session.execute(update(delivery.ContactDeliveryTable).where(
            delivery.ContactDeliveryTable.id == row.id,
        ).values(lease_until=utc_now() - timedelta(seconds=1)))
        session.commit()
    replacement = delivery._claim(row.id)
    assert replacement and replacement != tokens[0]
    delivery._finish(row.id, tokens[0], "sent")
    assert delivery._rows(41)[0].state == "pending"
    delivery._finish(row.id, replacement, "sent")
    assert delivery._rows(41)[0].state == "sent"


def test_crash_after_both_sent_still_finalizes_without_duplicate_send(monkeypatch, contact_store):
    store, _ = contact_store
    assert delivery._enqueue(41)
    for row in delivery._rows(41):
        token = delivery._claim(row.id)
        delivery._finish(row.id, token, "sent")
    assert store.match.get(41).contact_sent is False
    assert delivery._due_matches() == [41]
    send = AsyncMock()
    monkeypatch.setattr(delivery, "_send_contact", send)
    assert asyncio.run(delivery.deliver_match_contacts(AsyncMock(), 41, force_retry=False)) is True
    send.assert_not_awaited()
    assert delivery._due_matches() == []


def test_recovery_and_menu_queries_compile_with_real_models(contact_store):
    store, _ = contact_store
    with Session(store.engine) as session:
        session.execute(delete(delivery.UsersTable))
        session.commit()
    # Missing users mean no disclosure and no recoverable match.
    assert delivery._recover_unqueued() == []
    assert delivery.pending_reveal_matches(7) == []


def test_recovery_epoch_survives_restarts_without_replaying_old_matches(contact_store):
    first_start = delivery.initialize_contact_delivery()
    assert delivery.initialize_contact_delivery() == first_start


@pytest.mark.parametrize("invalidated", ["blocked", "deleted_user", "changed_profile", "deleted_match"])
def test_pending_contacts_do_not_reveal_obsolete_pair(monkeypatch, contact_store, invalidated):
    store, users = contact_store
    assert delivery._enqueue(41)
    if invalidated == "blocked":
        with Session(store.engine) as session:
            session.add(delivery.PersistentBlockTable(user_id=8, blocked_user_id=7))
            session.commit()
    elif invalidated == "deleted_user":
        # Leave the repository's cached user intact: delivery must use SQL.
        with Session(store.engine) as session:
            session.execute(delete(delivery.UsersTable).where(delivery.UsersTable.user_id == 8))
            session.commit()
    elif invalidated == "changed_profile":
        with Session(store.engine) as session:
            session.execute(update(delivery.UsersTable).where(
                delivery.UsersTable.user_id == 8,
            ).values(profile_version=2))
            session.commit()
    else:
        with Session(store.engine) as session:
            session.execute(delete(delivery.MatchTable))
            session.commit()
    send = AsyncMock()
    monkeypatch.setattr(delivery, "_send_contact", send)
    assert asyncio.run(delivery.deliver_match_contacts(AsyncMock(), 41)) is False
    send.assert_not_awaited()
    assert [row.state for row in delivery._rows(41)] == ["cancelled", "cancelled"]


def test_contact_fallback_is_protected_and_rechecks_after_get_chat(monkeypatch):
    monkeypatch.setattr(delivery, "_current_pair", lambda _: (SimpleNamespace(), 7, 8))
    monkeypatch.setattr(delivery, "send_rich_match", AsyncMock(side_effect=RuntimeError("unsupported")))
    bot = AsyncMock()
    bot.get_chat.return_value = SimpleNamespace(username="person")
    asyncio.run(delivery._send_contact(bot, 7, 8, 41))
    assert bot.send_message.await_args.kwargs["protect_content"] is True
    assert "https://t.me/person" in bot.send_message.await_args.kwargs["text"]
    monkeypatch.setattr(delivery, "_current_pair", lambda _: None)
    bot.send_message.reset_mock()
    with pytest.raises(delivery._ObsoleteMatch):
        asyncio.run(delivery._send_contact(bot, 7, 8, 41))
    bot.send_message.assert_not_awaited()
