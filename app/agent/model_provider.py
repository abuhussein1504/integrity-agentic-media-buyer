from pydantic_ai.models.groq import GroqModel, GroqModelSettings
from pydantic_ai.providers.groq import GroqProvider

from app.config import get_settings

AGENT_SETTINGS: GroqModelSettings = {"groq_reasoning_effort": "low", "max_tokens": 2000}
EXTRACTOR_SETTINGS: GroqModelSettings = {
    "groq_reasoning_effort": "low",
    "max_tokens": 300,
    "temperature": 0,
}


def build_model() -> GroqModel:
    settings = get_settings()
    return GroqModel(
        settings.model_name,
        provider=GroqProvider(api_key=settings.model_api_key.get_secret_value()),
    )
