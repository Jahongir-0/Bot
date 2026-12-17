from types import SimpleNamespace

import pytest

from services.hub_service import HubService


class QuizCommentsBot:
    def __init__(self, linked_chat_id=-1002, member_status="administrator", can_send_messages=None):
        self.channel = SimpleNamespace(type="channel", linked_chat_id=linked_chat_id)
        self.discussion = SimpleNamespace(
            type="supergroup",
            permissions=SimpleNamespace(can_send_messages=can_send_messages),
        )
        self.member = SimpleNamespace(status=member_status)

    async def get_me(self):
        return SimpleNamespace(id=100)

    async def get_chat(self, chat_id):
        return self.channel if chat_id == -1001 else self.discussion

    async def get_chat_member(self, chat_id, user_id):
        assert chat_id == -1002
        assert user_id == 100
        return self.member


@pytest.mark.asyncio
async def test_quiz_comments_require_discussion_group():
    ready, reason = await HubService.quiz_comments_ready(
        QuizCommentsBot(linked_chat_id=None),
        [{"id": -1001, "title": "Official"}],
    )

    assert ready is False
    assert "muhokama guruhini ulang" in reason


@pytest.mark.asyncio
async def test_quiz_comments_require_bot_admin_and_open_group():
    not_admin, _ = await HubService.quiz_comments_ready(
        QuizCommentsBot(member_status="member"),
        [{"id": -1001, "title": "Official"}],
    )
    closed, reason = await HubService.quiz_comments_ready(
        QuizCommentsBot(can_send_messages=False),
        [{"id": -1001, "title": "Official"}],
    )

    assert not_admin is False
    assert closed is False
    assert "xabar yozishga ruxsat bering" in reason


@pytest.mark.asyncio
async def test_quiz_comments_are_ready_when_linked_and_bot_can_moderate():
    ready, reason = await HubService.quiz_comments_ready(
        QuizCommentsBot(),
        [{"id": -1001, "title": "Official"}],
    )

    assert ready is True
    assert reason == ""
