import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


NOTIFY_MODES = {"all", "replies", "important", "off"}
AI_PROVIDERS = {"openai", "anthropic", "gemini"}


def _notify_mode(value: str | None) -> str:
    value = (value or "all").strip().lower()
    # Старые значения true/false из прошлых версий .env
    if value in {"1", "true", "yes", "on", "да"}:
        return "all"
    if value in {"0", "false", "no", "нет"}:
        return "off"
    if value not in NOTIFY_MODES:
        raise RuntimeError(f"NOTIFY_OWNER должен быть одним из: {', '.join(sorted(NOTIFY_MODES))}")
    return value


def _ai_provider(value: str | None) -> str:
    value = (value or "openai").strip().lower()
    if value not in AI_PROVIDERS:
        raise RuntimeError(f"AI_PROVIDER должен быть одним из: {', '.join(sorted(AI_PROVIDERS))}")
    return value


@dataclass(frozen=True)
class Config:
    telegram_token: str
    replies_file: Path
    db_path: Path
    reply_delay_seconds: float
    owner_takeover_minutes: int
    reply_cooldown_minutes: int
    notify_mode: str  # all | replies | important | off
    owner_id: int | None
    mark_as_read: bool
    # ИИ-ответы (необязательно): включаются, если задан AI_API_KEY
    ai_api_key: str | None = None
    ai_provider: str = "openai"  # openai (любой OpenAI-совместимый API) | anthropic
    ai_base_url: str | None = None
    ai_model: str = ""
    ai_system_prompt: str = ""
    ai_timeout_seconds: float = 20.0
    ai_all_replies: bool = False
    ai_context_turns: int = 0
    ai_personality: str = ""
    groq_api_key: str = ""
    groq_model: str = "llama-3.1-8b-instant"
    ai_fallback_model: str = "gemini-flash-lite-latest"

    @classmethod
    def from_env(cls) -> "Config":
        load_dotenv()
        token = os.getenv("TELEGRAM_BOT_TOKEN") or os.getenv("BOT_TOKEN")
        if not token:
            raise RuntimeError("Не задан TELEGRAM_BOT_TOKEN (см. .env.example)")
        ai_api_key = (os.getenv("AI_API_KEY") or "").strip() or None
        ai_model = (os.getenv("AI_MODEL") or "").strip()
        provider = _ai_provider(os.getenv("AI_PROVIDER"))
        base_url = (os.getenv("AI_BASE_URL") or "").strip() or None
        # Не отправляем ключи Google на произвольный совместимый сервер.
        if not ai_api_key and not base_url:
            gemini_key = os.getenv("GEMINI_API_KEY", "").strip()
            if gemini_key and not os.getenv("AI_PROVIDER", "").strip():
                provider = "gemini"
            if provider == "gemini":
                ai_api_key = gemini_key or os.getenv("API_KEY", "").strip() or None
        if ai_api_key and provider == "gemini":
            ai_model = ai_model or "gemini-flash-latest"
        if ai_api_key and not ai_model:
            raise RuntimeError("Задан AI_API_KEY, но не задан AI_MODEL (см. .env.example)")
        return cls(
            telegram_token=token,
            replies_file=Path(os.getenv("REPLIES_FILE", "replies.toml")),
            db_path=Path(os.getenv("DB_PATH", "data/bot.sqlite3")),
            reply_delay_seconds=float(os.getenv("REPLY_DELAY_SECONDS", "8")),
            owner_takeover_minutes=int(os.getenv("OWNER_TAKEOVER_MINUTES", "30")),
            reply_cooldown_minutes=int(os.getenv("REPLY_COOLDOWN_MINUTES", "60")),
            notify_mode=_notify_mode(os.getenv("NOTIFY_OWNER")),
            owner_id=int(os.environ["OWNER_ID"]) if os.getenv("OWNER_ID", "").strip() else None,
            mark_as_read=os.getenv("MARK_AS_READ", "true").strip().lower() not in {"0", "false", "no", "нет"},
            ai_api_key=ai_api_key,
            ai_provider=provider,
            ai_base_url=base_url,
            ai_model=ai_model,
            ai_system_prompt=os.getenv("AI_SYSTEM_PROMPT", "").strip(),
            ai_context_turns=max(0, min(10, int(os.getenv("AI_CONTEXT_TURNS") or 0))),
            ai_fallback_model=os.getenv("AI_FALLBACK_MODEL", "gemini-flash-lite-latest").strip(),
            groq_api_key=os.getenv("GROQ_API_KEY", "").strip(),
            groq_model=os.getenv("GROQ_MODEL", "").strip() or "llama-3.1-8b-instant",
            ai_personality=os.getenv("AI_PERSONALITY", "").strip(),
            ai_all_replies=os.getenv("AI_ALL_REPLIES", "").strip().lower() in {"true", "1", "yes", "on"},
            ai_timeout_seconds=float(os.getenv("AI_TIMEOUT_SECONDS", "20")),
        )
