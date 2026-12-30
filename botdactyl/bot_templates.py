#!/usr/bin/env python3
"""Optional starter templates for Python bots (empty container remains the default)."""

from __future__ import annotations

from typing import Any

BOT_TEMPLATES: dict[str, dict[str, Any]] = {
    "aiogram": {
        "title": "aiogram 3 (Telegram)",
        "description": "Минимальный асинхронный бот на aiogram 3.x",
        "startup_cmd": "python bot.py",
        "requirements": "aiogram>=3.13,<4\n",
        "files": {
            "bot.py": '''import asyncio
import logging
import os

from aiogram import Bot, Dispatcher
from aiogram.filters import CommandStart
from aiogram.types import Message

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
TOKEN = os.environ.get("BOT_TOKEN", "").strip()
dp = Dispatcher()


@dp.message(CommandStart())
async def start_handler(message: Message) -> None:
    await message.answer("Привет! Бот запущен в BotDactyl.")


async def main() -> None:
    if not TOKEN:
        raise RuntimeError("Set BOT_TOKEN in Env tab")
    bot = Bot(token=TOKEN)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
'''
        },
    },
    "discord": {
        "title": "discord.py (Discord)",
        "description": "Минимальный Discord-бот с командой !ping",
        "startup_cmd": "python bot.py",
        "requirements": "discord.py>=2.4,<3\n",
        "files": {
            "bot.py": '''import logging
import os

import discord
from discord.ext import commands

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
TOKEN = os.environ.get("DISCORD_TOKEN", "").strip()

intents = discord.Intents.default()
intents.message_content = True
bot = commands.Bot(command_prefix="!", intents=intents)


@bot.event
async def on_ready() -> None:
    logging.info("Logged in as %s", bot.user)


@bot.command()
async def ping(ctx: commands.Context) -> None:
    await ctx.send(f"Pong! {round(bot.latency * 1000)}ms")


if __name__ == "__main__":
    if not TOKEN:
        raise RuntimeError("Set DISCORD_TOKEN in Env tab")
    bot.run(TOKEN)
'''
        },
    },
}
