import asyncio
import logging

from aiogram import Bot, Dispatcher

from .ai import AiResponder
from .config import Config
from .handlers import create_router
from .replies import TemplateStore
from .storage import Storage


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    config = Config.from_env()
    storage = Storage(config.db_path)
    templates = TemplateStore(config.replies_file)

    ai = None
    if config.ai_api_key:
        ai = AiResponder(
            config.ai_provider,
            config.ai_api_key,
            config.ai_base_url,
            config.ai_model,
            config.ai_system_prompt,
            config.ai_timeout_seconds,
            personality=config.ai_personality,
            groq_api_key=config.groq_api_key,
            groq_model=config.groq_model,
            fallback_model=config.ai_fallback_model,
        )
        logging.getLogger(__name__).info("ИИ-ответы включены: %s, модель %s", config.ai_provider, config.ai_model)

    bot = Bot(config.telegram_token)
    dp = Dispatcher()
    dp.include_router(create_router(config, storage, templates, ai))
    try:
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        storage.close()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
