import json
import os
import random
import re
from dataclasses import dataclass
from datetime import date, datetime, time
from functools import cache
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TypedDict
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


class Assignment(TypedDict):
    recipient: str


class Player(Assignment, total=False):
    gift: str
    chat_id: int


State = dict[str, Player]


@dataclass(frozen=True)
class Season:
    year: int
    timezone: ZoneInfo
    participants: tuple[str, ...]
    exceptions: frozenset[frozenset[str]]
    budget: str | None = None
    exchange_date: date | None = None
    wish_deadline: datetime | None = None
    organizer: str | None = None
    exchange_time: time | None = None

    @property
    def state_path(self) -> Path:
        return Path("data") / f"{self.year}.json"


def normalize_username(value: str) -> str:
    return value.strip().removeprefix("@").lower()


def config_username(value: object) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"@?[a-zA-Z0-9_]{1,32}", value.strip()):
        raise ValueError("Укажите Telegram username участника, например @santa_friend.")
    return normalize_username(value)


def read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise ValueError(f"{path}, строка {error.lineno}: проверьте формат JSON.") from error
    if not isinstance(data, dict):
        raise ValueError(f"{path}: ожидается объект JSON.")
    return data


def load_season(path: Path) -> Season:
    if not path.exists():
        raise ValueError(f"Создайте {path} по примеру season.example.json.")
    settings = read_json(path)

    year = settings.get("year")
    if type(year) is not int or not 1 <= year <= 9999:
        raise ValueError("В поле year укажите год целым числом.")
    timezone_name = settings.get("timezone")
    try:
        timezone = ZoneInfo(timezone_name) if isinstance(timezone_name, str) else None
    except (ValueError, ZoneInfoNotFoundError):
        timezone = None
    if timezone is None:
        raise ValueError("В поле timezone укажите часовой пояс, например Europe/Moscow.")

    names = settings.get("participants")
    if not isinstance(names, list) or len(names) < 2:
        raise ValueError("В списке participants должно быть хотя бы два участника.")
    participants = tuple(config_username(name) for name in names)
    if len(set(participants)) != len(participants):
        raise ValueError("В списке participants повторяется Telegram username.")

    pairs = settings.get("exceptions", [])
    if not isinstance(pairs, list):
        raise ValueError("В поле exceptions укажите список пар.")
    exceptions = set()
    for pair in pairs:
        if not isinstance(pair, list) or len(pair) != 2:
            raise ValueError("В каждом исключении должно быть ровно два имени.")
        first, second = map(config_username, pair)
        if first == second or first not in participants or second not in participants:
            raise ValueError("В каждом исключении нужны два разных имени из participants.")
        exceptions.add(frozenset((first, second)))

    budget = settings.get("budget")
    if budget is not None and (not isinstance(budget, str) or not budget.strip()):
        raise ValueError("В поле budget укажите бюджет текстом.")

    exchange = settings.get("exchange_date")
    try:
        exchange_date = date.fromisoformat(exchange) if exchange is not None else None
    except (TypeError, ValueError) as error:
        raise ValueError("В поле exchange_date укажите дату в формате ГГГГ-ММ-ДД.") from error

    exchange_time = None
    exchange_time_text = settings.get("exchange_time")
    if exchange_time_text is not None:
        if exchange_date is None:
            raise ValueError("Для exchange_time сначала укажите exchange_date.")
        if not isinstance(exchange_time_text, str) or not re.fullmatch(
            r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", exchange_time_text
        ):
            raise ValueError("В поле exchange_time укажите время в формате ЧЧ:ММ.")
        exchange_time = time.fromisoformat(exchange_time_text)

    deadline = settings.get("wish_deadline")
    try:
        wish_deadline = datetime.fromisoformat(deadline) if deadline is not None else None
    except (TypeError, ValueError) as error:
        raise ValueError("В поле wish_deadline укажите дату и время, например 2026-12-26T21:00.") from error
    if wish_deadline is not None and wish_deadline.tzinfo is None:
        wish_deadline = wish_deadline.replace(tzinfo=timezone)

    organizer = settings.get("organizer")
    return Season(
        year, timezone, participants, frozenset(exceptions),
        budget=budget,
        exchange_date=exchange_date,
        exchange_time=exchange_time,
        wish_deadline=wish_deadline,
        organizer=config_username(organizer) if organizer is not None else None,
    )


def draw_recipients(season: Season) -> State:
    first, *others = season.participants

    def allowed(sender: str, recipient: str) -> bool:
        return frozenset((sender, recipient)) not in season.exceptions

    @cache
    def complete_ring(sender: str, remaining: frozenset[str]) -> tuple[str, ...] | None:
        if not remaining:
            return () if allowed(sender, first) else None

        candidates = sorted(name for name in remaining if allowed(sender, name))
        random.shuffle(candidates)
        for recipient in candidates:
            tail = complete_ring(recipient, remaining - {recipient})
            if tail is not None:
                return (recipient, *tail)
        return None

    ring = complete_ring(first, frozenset(others))
    if ring is None:
        raise ValueError("С этими исключениями жеребьёвка невозможна. Проверьте список пар.")

    return {
        sender: {"recipient": recipient}
        for sender, recipient in zip((first, *ring), (*ring, first))
    }


def load_state(season: Season) -> State:
    path = season.state_path
    if not path.exists():
        raise ValueError("Жеребьёвки пока нет. Сначала запустите python bot.py draw.")
    state = {}
    for name, entry in read_json(path).items():
        username = normalize_username(name)
        if (
            username in state
            or not isinstance(entry, dict)
            or not isinstance(entry.get("recipient"), str)
            or ("gift" in entry and not isinstance(entry["gift"], str))
            or ("chat_id" in entry and (type(entry["chat_id"]) is not int or entry["chat_id"] <= 0))
        ):
            raise ValueError(f"{path}: повреждён файл жеребьёвки.")
        state[username] = {**entry, "recipient": normalize_username(entry["recipient"])}
    if state.keys() != set(season.participants):
        raise ValueError(f"{path}: состав участников отличается от season.json.")
    recipient = season.participants[0]
    visited = set()
    while recipient in state and recipient not in visited:
        visited.add(recipient)
        recipient = state[recipient]["recipient"]
    if visited != state.keys() or recipient != season.participants[0]:
        raise ValueError(f"{path}: пары жеребьёвки не образуют один круг.")
    return state


def save_state(path: Path, state: State, *, create: bool = False) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as file:
        temporary_path = Path(file.name)
        try:
            json.dump(state, file, indent=2, ensure_ascii=False)
            file.write("\n")
            file.flush()
            os.fsync(file.fileno())
            if create:
                # Publish the complete file without replacing an existing draw.
                os.link(temporary_path, path)
            else:
                temporary_path.replace(path)
        finally:
            temporary_path.unlink(missing_ok=True)
