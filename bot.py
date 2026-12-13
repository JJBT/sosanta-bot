import argparse
import logging
import os
from datetime import datetime, timezone
from html import escape
from pathlib import Path

from dotenv import load_dotenv
from telegram import ForceReply, InlineKeyboardButton, InlineKeyboardMarkup, Message, Update
from telegram.constants import ChatType, MessageLimit, ParseMode
from telegram.error import TelegramError
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from constants import PARTY_POOPER_EMOJI, SPARKLES_EMOJI
from utils import Player, Season, State, draw_recipients, load_season, load_state, normalize_username, save_state


logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", level=logging.INFO
)
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger(__name__)

NEW_WISH_PROMPT = "Ответь на это сообщение и расскажи, что хочешь получить 🎁"
EDIT_WISH_PROMPT = "Ответь на это сообщение новым пожеланием 🎁"
SHOW_BUTTON = InlineKeyboardButton("Кому дарю", callback_data="recipient")
SHOW_MENU = InlineKeyboardMarkup.from_button(SHOW_BUTTON)


def username_of(update: Update) -> str:
    user = update.effective_user
    return normalize_username(user.username or "") if user else ""


def player_menu(season: Season, username: str, has_wish: bool) -> InlineKeyboardMarkup:
    if has_wish:
        rows = [
            [InlineKeyboardButton("Моё пожелание", callback_data="wish"), SHOW_BUTTON],
            [InlineKeyboardButton("До Нового года", callback_data="countdown")],
        ]
    else:
        rows = [[InlineKeyboardButton("Написать пожелание", callback_data="wish_new")]]
    if username == season.organizer:
        rows.append([InlineKeyboardButton("Статус пожеланий", callback_data="status")])
    return InlineKeyboardMarkup(rows)


def save_player(context: ContextTypes.DEFAULT_TYPE, username: str, player: Player) -> bool:
    updated_state = {**context.bot_data["state"], username: player}
    try:
        save_state(context.bot_data["season"].state_path, updated_state)
    except OSError:
        logger.exception("Could not save game state")
        return False
    context.bot_data["state"] = updated_state
    return True


async def find_player(update: Update, context: ContextTypes.DEFAULT_TYPE) -> str | None:
    username = username_of(update)
    message = update.effective_message
    player = context.bot_data["state"].get(username)
    if player is None or player.get("chat_id", message.chat_id) != message.chat_id:
        await message.reply_text(
            "Тебя пока нет в списке участников. Напиши организатору и сообщи свой Telegram @username."
        )
        return None
    if "chat_id" not in player:
        if not save_player(context, username, {**player, "chat_id": message.chat_id}):
            await message.reply_text("Не получилось открыть игру. Попробуй ещё раз.")
            return None
    return username


def editing_closed(season: Season) -> bool:
    return season.wish_deadline is not None and datetime.now(timezone.utc) >= season.wish_deadline


async def reply_with_wish(
    message: Message, title: str, gift: str, menu: InlineKeyboardMarkup | None = None
):
    text = f"{title}\n\n{gift}"
    if len(text.encode("utf-16-le")) // 2 <= MessageLimit.MAX_TEXT_LENGTH:
        await message.reply_text(text, reply_markup=menu)
    else:
        await message.reply_text(title)
        await message.reply_text(gift, reply_markup=menu)


async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    season = context.bot_data["season"]
    state = context.bot_data["state"]
    username = username_of(update)
    if username == season.organizer and username not in state:
        await status_command(update, context)
        return
    username = await find_player(update, context)
    if username is None:
        return

    first_name = escape(update.effective_user.first_name)
    has_wish = "gift" in state[username]
    lines = [f"<b>Привет, {first_name}! Это Сосанта 🎄</b>"]
    if season.budget:
        lines.append(f"🎁 Бюджет — {escape(season.budget)}")
    if season.exchange_date:
        exchange = f"📅 Обмен подарками — {season.exchange_date:%d.%m.%Y}"
        if season.exchange_time is not None:
            exchange += f" в {season.exchange_time:%H:%M}"
        lines.append(exchange)
    if season.wish_deadline:
        deadline = season.wish_deadline.astimezone(season.timezone)
        lines.append(f"✏️ Пожелание можно изменить до {deadline:%d.%m.%Y, %H:%M}")
    lines.append(
        "\nТвоё пожелание уже сохранено."
        if has_wish
        else "\nНапиши, что хочешь получить. Я сам сообщу, когда можно будет выбрать подарок."
    )
    await update.effective_message.reply_text(
        "\n".join(lines), parse_mode=ParseMode.HTML,
        reply_markup=player_menu(season, username, has_wish),
    )


async def show_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    username = await find_player(update, context)
    if username is None:
        return
    message = update.effective_message
    season = context.bot_data["season"]
    state = context.bot_data["state"]
    if "gift" not in state[username]:
        await message.reply_text(
            "Сначала оставь своё пожелание.",
            reply_markup=player_menu(season, username, False),
        )
        return

    recipient = state[username]["recipient"]
    if "gift" not in state[recipient]:
        await message.reply_text("Твой получатель ещё думает над пожеланием. Я напишу, как только оно появится ✨")
        return
    await reply_with_wish(message, f"🎁 Ты даришь подарок @{recipient}. Вот его пожелание", state[recipient]["gift"])


async def wish_action(update: Update, context: ContextTypes.DEFAULT_TYPE):
    username = await find_player(update, context)
    if username is None:
        return
    message = update.effective_message
    season = context.bot_data["season"]
    player = context.bot_data["state"][username]
    action = update.callback_query.data
    has_wish = "gift" in player
    if has_wish and action != "wish_edit":
        menu = None
        if not editing_closed(season):
            menu = InlineKeyboardMarkup.from_button(
                InlineKeyboardButton("Изменить", callback_data="wish_edit")
            )
        await reply_with_wish(message, "Твоё пожелание 🎁", player["gift"], menu)
    elif has_wish and editing_closed(season):
        await message.reply_text("Срок редактирования вышел. Сохранённое пожелание доступно в «Моё пожелание».")
    else:
        await message.reply_text(
            EDIT_WISH_PROMPT if has_wish else NEW_WISH_PROMPT,
            reply_markup=ForceReply(input_field_placeholder="Например, книга или чай"),
        )


async def notify_santa(context: ContextTypes.DEFAULT_TYPE, username: str, edited: bool):
    state = context.bot_data["state"]
    santa = next(player for player in state.values() if player["recipient"] == username)
    if "gift" not in santa or "chat_id" not in santa:
        return
    text = (
        "Твой получатель обновил пожелание ✏️"
        if edited
        else "Пожелание твоего получателя готово. Можно выбирать подарок 🎁"
    )
    try:
        await context.bot.send_message(santa["chat_id"], text, reply_markup=SHOW_MENU)
    except TelegramError:
        logger.warning("Could not send a wish notification", exc_info=True)


async def handle_gift_choosing(update: Update, context: ContextTypes.DEFAULT_TYPE):
    message = update.effective_message
    prompt = message.reply_to_message
    if (
        prompt is None
        or prompt.from_user is None
        or prompt.from_user.id != context.bot.id
        or prompt.text not in {NEW_WISH_PROMPT, EDIT_WISH_PROMPT}
    ):
        return
    username = await find_player(update, context)
    if username is None:
        return

    season = context.bot_data["season"]
    state = context.bot_data["state"]
    player = state[username]
    edited = "gift" in player
    if edited and prompt.text != EDIT_WISH_PROMPT:
        await message.reply_text(
            "Пожелание уже сохранено. Открой «Моё пожелание», если хочешь его изменить.",
            reply_markup=player_menu(season, username, True),
        )
        return
    if edited and editing_closed(season):
        await message.reply_text("Срок редактирования вышел. Твоё сохранённое пожелание осталось прежним.")
        return

    gift = message.text.strip()
    if not gift:
        await message.reply_text("Пожелание пока пустое. Ответь на мой запрос текстом.")
        return
    changed = gift != player.get("gift")
    if changed and not save_player(context, username, {**player, "gift": gift}):
        await message.reply_text("Пожелание не сохранилось. Попробуй отправить его ещё раз.")
        return

    title = "Пожелание сохранено ✨"
    if not edited:
        title += (
            "\nПожелание твоего получателя уже готово. Можно выбирать подарок!"
            if "gift" in state[player["recipient"]]
            else "\nЯ напишу, когда твой получатель оставит пожелание."
        )
    try:
        await reply_with_wish(message, title, gift, player_menu(season, username, True))
    finally:
        if changed:
            await notify_santa(context, username, edited)


async def countdown_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    username = await find_player(update, context)
    if username is None:
        return
    message = update.effective_message
    season = context.bot_data["season"]
    if "gift" not in context.bot_data["state"][username]:
        await message.reply_text(
            "Сначала оставь своё пожелание.",
            reply_markup=player_menu(season, username, False),
        )
        return

    new_year = datetime(season.year, 1, 1, tzinfo=season.timezone)
    time_remaining = new_year - datetime.now(timezone.utc)
    if time_remaining.total_seconds() <= 0:
        await message.reply_text(f"С Новым {season.year} годом! {PARTY_POOPER_EMOJI}")
        return

    hours, remainder = divmod(time_remaining.seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    await message.reply_text(
        f"{SPARKLES_EMOJI} До наступления {season.year} года осталось: "
        f"{time_remaining.days} дней, {hours} часов, {minutes} минут и {seconds} секунд! {SPARKLES_EMOJI}"
    )


async def status_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    season = context.bot_data["season"]
    message = update.effective_message
    if username_of(update) != season.organizer:
        await message.reply_text("Эта команда доступна организатору.")
        return
    state = context.bot_data["state"]
    count = sum("gift" in player for player in state.values())
    await message.reply_text(f"🎁 Пожелания оставили {count} из {len(state)} участников.")


async def menu_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    chat = update.effective_chat
    if chat is None or chat.type != ChatType.PRIVATE:
        return
    action = query.data
    if action == "recipient":
        await show_command(update, context)
    elif action == "countdown":
        await countdown_command(update, context)
    elif action == "status":
        await status_command(update, context)
    else:
        await wish_action(update, context)


def create_application(token: str, season: Season, state: State) -> Application:
    application = Application.builder().token(token).build()
    application.bot_data.update(season=season, state=state)
    private = filters.ChatType.PRIVATE & filters.UpdateType.MESSAGE
    application.add_handler(CommandHandler("start", start_command, filters=private))
    application.add_handler(CommandHandler("show", show_command, filters=private))
    application.add_handler(CommandHandler("countdown", countdown_command, filters=private))
    application.add_handler(CommandHandler("status", status_command, filters=private))
    application.add_handler(
        CallbackQueryHandler(menu_callback, pattern=r"^(recipient|countdown|status|wish|wish_new|wish_edit)$")
    )
    application.add_handler(MessageHandler(private & filters.TEXT & ~filters.COMMAND, handle_gift_choosing))
    return application


def main():
    parser = argparse.ArgumentParser(description="SoSanta Bot")
    parser.add_argument("action", nargs="?", default="run", choices=("run", "draw"))
    args = parser.parse_args()

    try:
        season = load_season(Path("season.json"))
        if args.action == "draw":
            path = season.state_path
            if path.exists():
                parser.error(f"Жеребьёвка в {path} уже есть.")
            try:
                save_state(path, draw_recipients(season), create=True)
            except FileExistsError:
                if path.exists():
                    parser.error(f"Жеребьёвка в {path} уже есть.")
                raise
            print(f"Жеребьёвка на {season.year} год сохранена в {path}.")
            return

        state = load_state(season)
        load_dotenv()
        token = os.getenv("TOKEN")
        if not token:
            raise ValueError("Укажите Telegram-токен в TOKEN или в файле .env.")
    except (OSError, ValueError) as error:
        parser.error(str(error))

    create_application(token, season, state).run_polling(allowed_updates=[Update.MESSAGE, Update.CALLBACK_QUERY])


if __name__ == "__main__":
    main()
