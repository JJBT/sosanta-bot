import unittest
from dataclasses import replace
from datetime import date, datetime, time, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, patch
from zoneinfo import ZoneInfo

from telegram import ForceReply, Update, User
from telegram.error import Forbidden
from telegram.ext import ExtBot

from bot import EDIT_WISH_PROMPT, NEW_WISH_PROMPT, create_application
from utils import Season, load_season, load_state


BOT = {"id": 123456, "first_name": "SoSanta", "is_bot": True, "username": "sosanta_test_bot"}
PLAYERS = ("first_friend", "second_friend", "third_friend")


async def initialize_fake(bot):
    bot._bot_user = User(**BOT)


class BotTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.start_patch(patch.object(Season, "state_path", Path(directory.name) / "2027.json"))
        self.season = Season(
            2027, ZoneInfo("UTC"), PLAYERS, frozenset(),
            budget="до 30 €",
            exchange_date=date(2026, 12, 31),
            exchange_time=time(0, 1),
            organizer="my_organizer",
        )
        state = {
            sender: {"recipient": recipient}
            for sender, recipient in zip(PLAYERS, (*PLAYERS[1:], PLAYERS[0]))
        }
        self.app = create_application("123456:offline", self.season, state)
        self.start_patch(patch.object(ExtBot, "initialize", initialize_fake))
        self.messages = self.start_patch(patch.object(ExtBot, "send_message", new_callable=AsyncMock))
        self.start_patch(patch.object(ExtBot, "answer_callback_query", new_callable=AsyncMock))
        self.errors = []

        async def record_error(update, context):
            self.errors.append(context.error)

        self.app.add_error_handler(record_error)
        await self.app.initialize()
        self.addAsyncCleanup(self.app.shutdown)

    def start_patch(self, patcher):
        result = patcher.start()
        self.addCleanup(patcher.stop)
        return result

    async def send(self, username, text=None, *, group=False, button=None, prompt=None, author=BOT):
        user_id = dict(zip(PLAYERS, (101, 102, 103))).get(username, 104)
        user = {"id": user_id, "is_bot": False, "first_name": "A < B", "username": username}
        chat = {"id": -101 if group else user_id, "type": "group" if group else "private"}
        message = {"message_id": 42, "date": 1797000000, "chat": chat, "from": user}

        if button is not None:
            message.update(text="Кнопки", **{"from": BOT})
            update = {
                "update_id": 1,
                "callback_query": {
                    "id": "fake-query", "from": user, "chat_instance": "fake-chat",
                    "message": message, "data": button,
                },
            }
        else:
            message.update(text=text)
            if text.startswith("/"):
                message["entities"] = [{"type": "bot_command", "offset": 0, "length": len(text)}]
            if prompt:
                message["reply_to_message"] = {
                    **message, "message_id": 41, "from": author, "text": prompt,
                }
            update = {"update_id": 1, "message": message}

        self.messages.reset_mock()
        await self.app.process_update(Update.de_json(update, self.app.bot))
        self.assertEqual(self.errors, [])
        return [
            (*call.args, call.kwargs.get("reply_markup")) if call.args
            else (call.kwargs["chat_id"], call.kwargs["text"], call.kwargs.get("reply_markup"))
            for call in self.messages.await_args_list
        ]

    async def test_menu_saves_only_replies_to_the_bot_prompt(self):
        _, greeting, keyboard = (await self.send("first_friend", "/start"))[0]
        self.assertIn("A &lt; B", greeting)
        self.assertIn("до 30 €", greeting)
        self.assertIn("31.12.2026 в 00:01", greeting)
        self.assertEqual(keyboard.inline_keyboard[0][0].text, "Написать пожелание")
        self.assertEqual(await self.send("first_friend", "привет"), [])
        self.assertEqual(
            await self.send("first_friend", "Книга", prompt=NEW_WISH_PROMPT, author={"id": 12, "first_name": "Друг", "is_bot": False}),
            [],
        )
        self.assertEqual(await self.send("first_friend", button="wish_new", group=True), [])
        self.assertNotIn("gift", load_state(self.season)["first_friend"])

        _, question, keyboard = (await self.send("first_friend", button="wish_new"))[0]
        self.assertIsInstance(keyboard, ForceReply)
        _, confirmation, keyboard = (await self.send("first_friend", "Книга", prompt=question))[0]
        self.assertIn("Книга", confirmation)
        self.assertEqual([button.text for button in keyboard.inline_keyboard[0]], ["Моё пожелание", "Кому дарю"])
        self.assertEqual(load_state(self.season)["first_friend"]["gift"], "Книга")
        self.assertEqual(load_state(self.season)["first_friend"]["chat_id"], 101)

    async def test_notifies_santa_when_a_wish_is_ready_or_edited(self):
        first_response = await self.send("first_friend", "Книга", prompt=NEW_WISH_PROMPT)
        self.assertEqual(len(first_response), 1)
        self.assertNotIn("@second_friend", (await self.send("first_friend", "/show"))[0][1])

        responses = await self.send("second_friend", "Чай", prompt=NEW_WISH_PROMPT)
        self.assertEqual([response[0] for response in responses], [102, 101])
        self.assertIn("Можно выбирать подарок", responses[1][1])
        self.assertEqual(responses[1][2].inline_keyboard[0][0].text, "Кому дарю")
        self.assertIn("Чай", (await self.send("first_friend", button="recipient"))[0][1])

        third_response = await self.send("third_friend", "Печенье", prompt=NEW_WISH_PROMPT)
        self.assertIn("уже готово", third_response[0][1])
        self.assertEqual(third_response[1][0], 102)

        edit_response = await self.send("second_friend", "Кофе", prompt=EDIT_WISH_PROMPT)
        self.assertEqual([response[0] for response in edit_response], [102, 101])
        self.assertIn("обновил", edit_response[1][1])
        self.assertIn("Кофе", (await self.send("first_friend", button="recipient"))[0][1])
        self.assertEqual(len(await self.send("second_friend", "Кофе", prompt=EDIT_WISH_PROMPT)), 1)

    async def test_closed_deadline_blocks_edits_but_accepts_a_first_wish(self):
        await self.send("first_friend", "Книга", prompt=NEW_WISH_PROMPT)
        _, question, _ = (await self.send("first_friend", button="wish_edit"))[0]
        self.app.bot_data["season"] = replace(
            self.season, wish_deadline=datetime(2000, 12, 27, tzinfo=timezone.utc)
        )

        self.assertIn("Срок редактирования вышел", (await self.send("first_friend", "Чай", prompt=question))[0][1])
        self.assertIn("Книга", (await self.send("first_friend", button="wish"))[0][1])
        self.assertIsNone((await self.send("first_friend", button="wish"))[0][2])
        await self.send("second_friend", "Чай", prompt=NEW_WISH_PROMPT)
        self.assertEqual(load_state(self.season)["second_friend"]["gift"], "Чай")

    async def test_status_is_private_and_available_to_organizer_outside_the_draw(self):
        self.assertIn("0 из 3", (await self.send("my_organizer", "/start"))[0][1])
        await self.send("first_friend", "Книга", prompt=NEW_WISH_PROMPT)
        self.assertIn("1 из 3", (await self.send("my_organizer", "/status"))[0][1])
        self.assertIn("организатору", (await self.send("first_friend", "/status"))[0][1])
        self.assertEqual(await self.send("my_organizer", "/status", group=True), [])

    async def test_failed_notification_keeps_the_wish_available(self):
        await self.send("first_friend", "Книга", prompt=NEW_WISH_PROMPT)

        async def block_notification(*args, **kwargs):
            if args:
                raise Forbidden("Bot was blocked")

        self.messages.side_effect = block_notification
        with self.assertLogs("bot", level="WARNING"):
            await self.send("second_friend", "Чай", prompt=NEW_WISH_PROMPT)
        self.assertEqual(load_state(self.season)["second_friend"]["gift"], "Чай")
        self.assertIn("Чай", (await self.send("first_friend", "/show"))[0][1])


class SeasonSettingsTests(unittest.TestCase):
    def test_example_uses_the_season_timezone_for_the_deadline(self):
        season = load_season(Path(__file__).resolve().parents[1] / "season.example.json")
        self.assertEqual(season.wish_deadline.tzinfo, season.timezone)
        self.assertEqual(season.exchange_time, time(20))
        self.assertEqual(season.organizer, "first_friend")
