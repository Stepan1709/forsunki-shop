"""Общее для фоновых циклов воркера."""

import asyncio
import contextlib


async def pause(stop: asyncio.Event, seconds: float) -> None:
    """Ждёт до следующего прохода цикла; при остановке процесса возвращается сразу."""
    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(stop.wait(), seconds)
