import logging

from app.config import get_settings
from app.security.audit import attach_redacting_filter


def setup_logging() -> None:
    logging.basicConfig(
        level=get_settings().log_level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    attach_redacting_filter()
    logging.getLogger("httpx").setLevel(logging.WARNING)
