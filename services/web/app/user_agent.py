"""Кто открыл страницу: человек или робот."""

import re

# Грубый, но достаточный признак бота: честные поисковые роботы и скрипты называют себя в User-Agent.
_BOT = re.compile(
    r"bot|crawl|spider|slurp|curl|wget|python|httpx|requests|java|go-http|monitor|uptime|probe|"
    r"headless|preview|scanner|facebookexternalhit|lighthouse",
    re.IGNORECASE,
)


def is_bot(user_agent: str | None) -> bool:
    """Пустой User-Agent считаем ботом: настоящие браузеры его всегда присылают."""
    return not user_agent or _BOT.search(user_agent) is not None
