from pathlib import Path
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock

from aiogram import Bot

from app.agent.deps import OutgoingFile
from app.bot.files import send_file


async def test_send_file_sends_a_document_with_its_caption(tmp_path: Path):
    path = tmp_path / "r.docx"
    path.write_bytes(b"x")
    bot = SimpleNamespace(send_document=AsyncMock())
    await send_file(
        cast(Bot, bot), 42, OutgoingFile(path=path, filename="Report.docx", caption="Hi")
    )
    chat_id, document = bot.send_document.await_args.args
    assert chat_id == 42 and document.filename == "Report.docx"
    assert bot.send_document.await_args.kwargs == {"caption": "Hi"}
    await send_file(cast(Bot, bot), 42, OutgoingFile(path=path, filename="R.docx", caption=""))
    assert bot.send_document.await_args.kwargs == {"caption": None}
