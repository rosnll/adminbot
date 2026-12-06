"""
Админ-бот для чата.
- Приветствует новичков
- Удаляет ссылки и запрещённые слова у обычных участников
- 3 предупреждения = мут на 1 час
- Команды для админов (ответом на сообщение): /ban /mute [минуты] /unmute /warns

Переменная окружения: BOT_TOKEN
Бота нужно добавить в чат и сделать администратором
(права: удалять сообщения, блокировать пользователей).
"""
import asyncio
import os
import re
from datetime import datetime, timedelta

from aiohttp import web
from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command
from aiogram.types import BotCommand, ChatPermissions, Message

bot = Bot(os.environ["BOT_TOKEN"])
dp = Dispatcher()

# ---- настройки ----
BAD_WORDS = ["казино", "ставки", "заработок без вложений"]  # свои слова
MAX_WARNS = 3
MUTE_MINUTES_AUTO = 60
WELCOME = "Привет, {name}! Правила чата: без спама и ссылок."

LINK_RE = re.compile(r"(https?://|t\.me/|www\.)", re.I)
warns: dict[tuple[int, int], int] = {}  # (chat_id, user_id) -> число предупреждений

GROUPS = F.chat.type.in_({"group", "supergroup"})


async def is_admin(chat_id: int, user_id: int) -> bool:
    member = await bot.get_chat_member(chat_id, user_id)
    return member.status in ("administrator", "creator")


async def admin_target(m: Message):
    """Проверяет, что команду дал админ и она ответом на сообщение. Возвращает цель или None."""
    if not await is_admin(m.chat.id, m.from_user.id):
        return None
    if not m.reply_to_message:
        await m.reply("Отправьте команду ответом на сообщение участника.")
        return None
    target = m.reply_to_message.from_user
    if await is_admin(m.chat.id, target.id):
        await m.reply("Админа трогать нельзя.")
        return None
    return target


# ---- приветствие ----
@dp.message(GROUPS, F.new_chat_members)
async def welcome(m: Message):
    for u in m.new_chat_members:
        if not u.is_bot:
            await m.answer(WELCOME.format(name=u.first_name))


# ---- инструкция ----
HELP_TEXT = (
    "👋 Я админ-бот для чата.\n\n"
    "Что я делаю сам:\n"
    "• Приветствую новых участников.\n"
    f"• Удаляю сообщения со ссылками и запрещёнными словами.\n"
    f"• За каждое такое сообщение даю предупреждение. "
    f"После {MAX_WARNS} предупреждений участник получает мут на {MUTE_MINUTES_AUTO} мин.\n"
    "• Админов не трогаю.\n\n"
    "Команды для админов (отправлять ОТВЕТОМ на сообщение участника):\n"
    "/ban — забанить участника навсегда.\n"
    "/kick — выгнать участника из чата (вернуться по ссылке он сможет).\n"
    "/mute 30 — мут на 30 минут (число можно менять, без числа — 60 мин).\n"
    "/unmute — снять мут и обнулить предупреждения.\n"
    "/warns — показать, сколько у участника предупреждений.\n\n"
    "Общие команды:\n"
    "/start, /help — показать эту инструкцию.\n\n"
    "Как подключить меня:\n"
    "1. Добавьте меня в чат.\n"
    "2. Сделайте администратором с правами «Удаление сообщений» и «Блокировка пользователей»."
)


@dp.message(Command("start", "help"))
async def help_cmd(m: Message):
    await m.answer(HELP_TEXT)


# ---- команды админов ----
@dp.message(GROUPS, Command("ban"))
async def ban(m: Message):
    t = await admin_target(m)
    if t:
        await bot.ban_chat_member(m.chat.id, t.id)
        await m.answer(f"🚫 {t.first_name} забанен.")


@dp.message(GROUPS, Command("kick"))
async def kick(m: Message):
    t = await admin_target(m)
    if t:
        # бан + сразу разбан = участник выгнан, но может вернуться по ссылке
        await bot.ban_chat_member(m.chat.id, t.id)
        await bot.unban_chat_member(m.chat.id, t.id, only_if_banned=True)
        warns.pop((m.chat.id, t.id), None)
        await m.answer(f"👢 {t.first_name} выгнан из чата.")


@dp.message(GROUPS, Command("mute"))
async def mute(m: Message):
    t = await admin_target(m)
    if not t:
        return
    parts = (m.text or "").split()
    minutes = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 60
    await bot.restrict_chat_member(
        m.chat.id, t.id,
        permissions=ChatPermissions(can_send_messages=False),
        until_date=datetime.now() + timedelta(minutes=minutes),
    )
    await m.answer(f"🔇 {t.first_name} в муте на {minutes} мин.")


@dp.message(GROUPS, Command("unmute"))
async def unmute(m: Message):
    t = await admin_target(m)
    if not t:
        return
    await bot.restrict_chat_member(
        m.chat.id, t.id,
        permissions=ChatPermissions(
            can_send_messages=True,
            can_send_polls=True,
            can_send_other_messages=True,
            can_add_web_page_previews=True,
        ),
    )
    warns.pop((m.chat.id, t.id), None)
    await m.answer(f"🔊 {t.first_name} снова может писать.")


@dp.message(GROUPS, Command("warns"))
async def show_warns(m: Message):
    t = await admin_target(m)
    if t:
        n = warns.get((m.chat.id, t.id), 0)
        await m.answer(f"Предупреждений у {t.first_name}: {n}/{MAX_WARNS}")


# ---- антиспам ----
@dp.message(GROUPS, F.text)
async def antispam(m: Message):
    if await is_admin(m.chat.id, m.from_user.id):
        return
    text = m.text.lower()
    if not (LINK_RE.search(text) or any(w in text for w in BAD_WORDS)):
        return

    await m.delete()
    key = (m.chat.id, m.from_user.id)
    warns[key] = warns.get(key, 0) + 1
    name = m.from_user.first_name

    if warns[key] >= MAX_WARNS:
        warns[key] = 0
        await bot.restrict_chat_member(
            m.chat.id, m.from_user.id,
            permissions=ChatPermissions(can_send_messages=False),
            until_date=datetime.now() + timedelta(minutes=MUTE_MINUTES_AUTO),
        )
        await m.answer(f"🔇 {name} в муте на {MUTE_MINUTES_AUTO} мин за спам.")
    else:
        await m.answer(f"⚠️ {name}, ссылки и спам запрещены ({warns[key]}/{MAX_WARNS}).")


async def health(request):
    return web.Response(text="ok")


async def run_web():
    """Мини-сервер, чтобы Render видел открытый порт и работал пингер."""
    app = web.Application()
    app.router.add_get("/", health)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", int(os.getenv("PORT", "10000")))
    await site.start()


async def main():
    await run_web()
    await bot.set_my_commands([
        BotCommand(command="help", description="Инструкция и список команд"),
        BotCommand(command="ban", description="Забанить (ответом на сообщение)"),
        BotCommand(command="kick", description="Выгнать из чата (ответом)"),
        BotCommand(command="mute", description="Мут на N минут (ответом)"),
        BotCommand(command="unmute", description="Снять мут (ответом)"),
        BotCommand(command="warns", description="Предупреждения участника (ответом)"),
    ])
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
