import asyncio
import os
from dataclasses import replace
from pathlib import Path

from aiogram import Bot, Dispatcher, F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import KeyboardButton, Message, ReplyKeyboardMarkup, ReplyKeyboardRemove

from game import MIN_PARTICIPANTS, Game, User


router = Router()
router.message.filter(F.chat.type == ChatType.PRIVATE)

CREATE = "Создать анкету"
PROFILE = "Моя анкета"
EDIT = "Редактировать анкету"
DELETE = "Удалить анкету"
LIST = "Список участников"
DRAW = "Провести жеребьёвку"
RETRY = "Повторить рассылку"
CANCEL = "Отмена"
CONFIRM_DELETE = "Да, удалить"
EDIT_FIELDS = {"Имя": "FirstName", "Фамилия": "LastName", "Пожелания": "Info"}
LOCKED = "Жеребьёвка уже состоялась. Анкеты закрыты."


class Form(StatesGroup):
    first_name = State()
    last_name = State()
    info = State()
    edit_field = State()
    edit_value = State()
    confirm_delete = State()


def keyboard(*rows: tuple[str, ...]) -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text=label) for label in row] for row in rows],
        resize_keyboard=True,
    )


def menu(game: Game, tg_id: int) -> ReplyKeyboardMarkup:
    rows = [(LIST,)]
    if tg_id in game.users:
        rows.append((PROFILE,))
        if game.pending is None:
            rows.append((EDIT, DELETE))
    elif game.pending is None:
        rows.append((CREATE,))

    if tg_id == game.admin_id:
        if game.pending is None:
            rows.append((DRAW,))
        elif game.pending:
            rows.append((RETRY,))
    return keyboard(*rows)


def card(user: User) -> str:
    return f"{user.full_name}\nПожелания: {user.Info}"


async def finish(message: Message, state: FSMContext, game: Game, text: str) -> None:
    await state.clear()
    await message.answer(text, reply_markup=menu(game, message.from_user.id))


@router.message(CommandStart())
async def start(message: Message, state: FSMContext, game: Game) -> None:
    tg_id = message.from_user.id
    game.register_start(tg_id)
    text = "Привет! Это «Тайный Санта». Создай анкету, чтобы участвовать."
    if tg_id in game.users:
        text = "Привет! Твоя анкета уже заполнена."
    if game.pending is not None:
        text = LOCKED
    if tg_id == game.admin_id:
        text += "\nТы администратор игры."
    await finish(message, state, game, text)


@router.message(Command("cancel"))
@router.message(F.text == CANCEL)
async def cancel(message: Message, state: FSMContext, game: Game) -> None:
    await finish(message, state, game, "Действие отменено.")


@router.message(Command("form"))
@router.message(F.text == CREATE)
async def create_form(message: Message, state: FSMContext, game: Game) -> None:
    if game.pending is not None:
        await finish(message, state, game, LOCKED)
        return
    if message.from_user.id in game.users:
        await finish(message, state, game, "У тебя уже есть анкета. Её можно отредактировать.")
        return
    await state.clear()
    await state.set_state(Form.first_name)
    await message.answer("Как тебя зовут? Напиши имя.", reply_markup=keyboard((CANCEL,)))


@router.message(Command("profile"))
@router.message(F.text == PROFILE)
async def show_profile(message: Message, state: FSMContext, game: Game) -> None:
    user = game.users.get(message.from_user.id)
    await finish(message, state, game, card(user) if user else "У тебя пока нет анкеты.")


def name_value(text: str) -> str:
    return " ".join(text.split())


@router.message(Command("edit"))
@router.message(F.text == EDIT)
async def edit_form(message: Message, state: FSMContext, game: Game) -> None:
    if game.pending is not None:
        await finish(message, state, game, LOCKED)
        return
    if message.from_user.id not in game.users:
        await finish(message, state, game, "Сначала создай анкету.")
        return
    await state.clear()
    await state.set_state(Form.edit_field)
    await message.answer(
        "Что изменить?", reply_markup=keyboard(tuple(EDIT_FIELDS), (CANCEL,))
    )


@router.message(Command("delete"))
@router.message(F.text == DELETE)
async def delete_form(message: Message, state: FSMContext, game: Game) -> None:
    if game.pending is not None:
        await finish(message, state, game, LOCKED)
        return
    if message.from_user.id not in game.users:
        await finish(message, state, game, "У тебя пока нет анкеты.")
        return
    await state.clear()
    await state.set_state(Form.confirm_delete)
    await message.answer(
        "Удалить твою анкету?", reply_markup=keyboard((CONFIRM_DELETE, CANCEL))
    )


def alphabetical_key(user: User) -> tuple[str, str, int]:
    return (
        user.LastName.casefold().replace("ё", "е"),
        user.FirstName.casefold().replace("ё", "е"),
        user.Id,
    )


@router.message(Command("list"))
@router.message(F.text == LIST)
async def list_users(message: Message, state: FSMContext, game: Game) -> None:
    await state.clear()
    markup = menu(game, message.from_user.id)
    if not game.users:
        await message.answer("Пока никто не создал анкету.", reply_markup=markup)
        return
    page = ["Участники"]
    length = len(page[0])
    for position, user in enumerate(sorted(game.users.values(), key=alphabetical_key), 1):
        line = f"{position}. {user.full_name}"
        if length + len(line) + 1 > 1800:
            await message.answer("\n".join(page), reply_markup=markup)
            page, length = [], 0
        page.append(line)
        length += len(line) + 1
    await message.answer("\n".join(page), reply_markup=markup)


@router.message(Command("draw"))
@router.message(F.text.in_({DRAW, RETRY}))
async def draw(message: Message, state: FSMContext, game: Game, bot: Bot) -> None:
    tg_id = message.from_user.id
    if tg_id != game.admin_id:
        await finish(message, state, game, "Жеребьёвку может провести только администратор.")
        return
    if game.pending is None:
        if len(game.users) < MIN_PARTICIPANTS:
            await finish(
                message, state, game,
                "Нужно хотя бы четыре участника с анкетами, чтобы даритель оставался в секрете.",
            )
            return
        game.start_draw()

    if not game.pending:
        await finish(message, state, game, "Результаты уже разосланы всем участникам.")
        return

    await state.clear()
    for giver, recipient in game.pending.items():
        try:
            await bot.send_message(
                giver,
                f"🎁 Ты даришь подарок этому участнику:\n\n{card(game.users[recipient])}",
                protect_content=True,
                reply_markup=menu(game, giver),
            )
        except TelegramAPIError:
            continue
        game.mark_delivered(giver)

    if game.pending:
        text = f"Не доставлено сообщений: {len(game.pending)}. Можно повторить рассылку."
    else:
        text = "Результаты разосланы всем участникам."
    await message.answer(text, reply_markup=menu(game, tg_id))


@router.message(Form.first_name, F.text, ~F.text.startswith("/"))
async def read_first_name(message: Message, state: FSMContext) -> None:
    name = name_value(message.text)
    if not 1 <= len(name) <= 60:
        await message.answer("Введи имя длиной от 1 до 60 символов.")
        return
    await state.update_data(first_name=name)
    await state.set_state(Form.last_name)
    await message.answer("Теперь напиши фамилию.")


@router.message(Form.last_name, F.text, ~F.text.startswith("/"))
async def read_last_name(message: Message, state: FSMContext) -> None:
    name = name_value(message.text)
    if not 1 <= len(name) <= 60:
        await message.answer("Введи фамилию длиной от 1 до 60 символов.")
        return
    await state.update_data(last_name=name)
    await state.set_state(Form.info)
    await message.answer("Что бы ты хотел получить? Если пожеланий нет, напиши «На твой выбор».")


@router.message(Form.info, F.text, ~F.text.startswith("/"))
async def read_info(message: Message, state: FSMContext, game: Game) -> None:
    if game.pending is not None:
        await finish(message, state, game, LOCKED)
        return
    info = message.text.strip()
    if not 1 <= len(info) <= 1000:
        await message.answer("Введи пожелания длиной от 1 до 1000 символов.")
        return
    data = await state.get_data()
    game.create_user(message.from_user.id, data["first_name"], data["last_name"], info)
    await finish(message, state, game, "Анкета сохранена.")


@router.message(Form.edit_field, F.text.in_(EDIT_FIELDS))
async def choose_edit_field(message: Message, state: FSMContext) -> None:
    await state.update_data(field=EDIT_FIELDS[message.text])
    await state.set_state(Form.edit_value)
    await message.answer("Введи новое значение.", reply_markup=keyboard((CANCEL,)))


@router.message(Form.edit_value, F.text, ~F.text.startswith("/"))
async def save_edit(message: Message, state: FSMContext, game: Game) -> None:
    if game.pending is not None:
        await finish(message, state, game, LOCKED)
        return
    field = (await state.get_data())["field"]
    value, limit = (
        (message.text.strip(), 1000) if field == "Info" else (name_value(message.text), 60)
    )
    if not 1 <= len(value) <= limit:
        await message.answer(f"Введи от 1 до {limit} символов.")
        return
    user = game.users[message.from_user.id]
    game.save_user(replace(user, **{field: value}))
    await finish(message, state, game, "Анкета обновлена.")


@router.message(Form.confirm_delete, F.text == CONFIRM_DELETE)
async def confirm_delete(message: Message, state: FSMContext, game: Game) -> None:
    if game.pending is not None:
        await finish(message, state, game, LOCKED)
        return
    game.delete_user(message.from_user.id)
    await finish(message, state, game, "Анкета удалена.")


@router.message(Form.edit_field)
@router.message(Form.confirm_delete)
async def use_keyboard(message: Message) -> None:
    await message.answer("Выбери действие на клавиатуре или нажми «Отмена».")


@router.message(StateFilter(Form.first_name, Form.last_name, Form.info, Form.edit_value))
async def use_text(message: Message) -> None:
    await message.answer("Пришли ответ текстом или нажми «Отмена».")


@router.message()
async def unknown(message: Message, game: Game) -> None:
    if game.admin_id is None:
        await message.answer("Нажми /start.", reply_markup=ReplyKeyboardRemove())
    else:
        await message.answer("Выбери действие на клавиатуре.", reply_markup=menu(game, message.from_user.id))


async def main() -> None:
    token = os.environ.get("BOT_TOKEN", "").strip()
    if not token:
        raise SystemExit("Укажи BOT_TOKEN в файле .env для Docker или в переменных окружения.")
    game = Game(Path(__file__).resolve().parent / "data" / "game.json")
    dispatcher = Dispatcher()
    dispatcher.include_router(router)
    # Process updates in order, including the first /start and the draw.
    await dispatcher.start_polling(Bot(token), game=game, handle_as_tasks=False)


if __name__ == "__main__":
    asyncio.run(main())
