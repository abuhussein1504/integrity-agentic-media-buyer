from unittest.mock import AsyncMock

from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import SendMessage

from app.bot.formatting import CHUNK_SIZE, reply_formatted, split_text, to_html


class TestToHtml:
    def test_bold_and_code(self):
        assert to_html("**hi** and `x`") == "<b>hi</b> and <code>x</code>"

    def test_html_characters_are_escaped(self):
        assert to_html("a < b & <script>") == "a &lt; b &amp; &lt;script&gt;"

    def test_headings_become_bold(self):
        assert to_html("## Title\ntext") == "<b>Title</b>\ntext"

    def test_dash_and_star_bullets(self):
        assert to_html("- one\n* two") == "• one\n• two"

    def test_plain_text_is_unchanged(self):
        assert to_html("Just a sentence.") == "Just a sentence."


class TestSplitText:
    def test_short_text_is_one_chunk(self):
        assert split_text("hello") == ["hello"]

    def test_empty_text_gives_no_chunks(self):
        assert split_text("") == []

    def test_cuts_at_a_line_break_when_possible(self):
        text = "a" * 60 + "\n" + "b" * 60
        assert split_text(text, limit=100) == ["a" * 60, "b" * 60]

    def test_cuts_hard_when_there_is_no_good_line_break(self):
        chunks = split_text("x" * 250, limit=100)
        assert [len(c) for c in chunks] == [100, 100, 50]

    def test_no_text_is_lost(self):
        text = "\n".join(f"line {i}" for i in range(2000))
        chunks = split_text(text)
        assert all(len(c) <= CHUNK_SIZE for c in chunks)
        assert "\n".join(chunks).replace("\n", "") == text.replace("\n", "")


def bad_request() -> TelegramBadRequest:
    return TelegramBadRequest(method=SendMessage(chat_id=1, text="x"), message="can't parse")


async def test_reply_sends_html():
    message = AsyncMock()
    await reply_formatted(message, "**hi**")
    message.answer.assert_awaited_once_with("<b>hi</b>", parse_mode=ParseMode.HTML)


async def test_reply_falls_back_to_plain_text_when_telegram_rejects_html():
    message = AsyncMock()
    message.answer.side_effect = [bad_request(), None]
    await reply_formatted(message, "**hi**")
    assert message.answer.await_args_list[1].args == ("**hi**",)
    assert message.answer.await_args_list[1].kwargs == {"parse_mode": None}


async def test_empty_answer_gets_a_default_message():
    message = AsyncMock()
    await reply_formatted(message, "   ")
    sent = message.answer.await_args.args[0]
    assert "no answer" in sent


async def test_long_answer_is_sent_in_several_messages():
    message = AsyncMock()
    await reply_formatted(message, ("word " * 2000).strip())
    assert message.answer.await_count >= 3
