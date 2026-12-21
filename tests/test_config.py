import os
from unittest.mock import patch

import pytest

from bot.config import Config


@pytest.mark.parametrize("env,expected", [
    ({"API_KEY": "generic"}, None),
    ({"API_KEY": "generic", "AI_PROVIDER": "gemini"}, "generic"),
    ({"GEMINI_API_KEY": "google"}, "google"),
    ({"GEMINI_API_KEY": "google", "AI_PROVIDER": "anthropic"}, None),
    ({"AI_PROVIDER": "gemini", "API_KEY": "generic", "AI_BASE_URL": "https://example.org"}, None),
    ({"AI_PROVIDER": "gemini", "AI_API_KEY": "primary", "API_KEY": "generic"}, "primary"),
])
def test_host_config(env, expected):
    with patch.dict(os.environ, {"BOT_TOKEN": "test", **env}, clear=True), patch("bot.config.load_dotenv"):
        cfg = Config.from_env()
    assert cfg.telegram_token == "test"
    assert cfg.ai_api_key == expected
    if expected:
        assert cfg.ai_provider == "gemini"
        assert cfg.ai_model == "gemini-flash-latest"
