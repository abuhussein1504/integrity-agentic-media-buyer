from pydantic_ai.models.groq import GroqModel
from pydantic_ai.providers.groq import GroqProvider

from app.config import get_settings


def build_model() -> GroqModel:
    settings = get_settings()
    return GroqModel(
        settings.model_name,
        provider=GroqProvider(api_key=settings.model_api_key.get_secret_value()),
    )
