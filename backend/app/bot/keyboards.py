"""Клавиатуры: persistent reply (главное меню) + inline (под решениями)."""
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
)

from app.config import settings, CREDIT_PACKAGES

# === Тексты кнопок главного меню ===
BTN_BUY_CREDITS = "💳 Пакеты задач"
BTN_BALANCE = "📊 Мой баланс"
BTN_HELP = "ℹ️ Помощь"


def main_menu_keyboard(is_premium: bool = False, is_admin: bool = False) -> ReplyKeyboardMarkup:
    """Главное меню. Кнопка покупки видна, когда платный контур активен
    (credit-mode ИЛИ free-mode с включённым paywall) и юзер не админ.

    Параметр is_premium сохранён для совместимости вызовов, в credit-модели не влияет.
    """
    show_buy = (not is_admin) and (not settings.free_mode or settings.free_paywall_enabled)
    if show_buy:
        keyboard = [
            [KeyboardButton(text=BTN_BUY_CREDITS)],
            [KeyboardButton(text=BTN_BALANCE), KeyboardButton(text=BTN_HELP)],
        ]
        placeholder = "📸 Кинь фото / ✍️ напиши условие или выбери из меню"
    else:
        keyboard = [[KeyboardButton(text=BTN_BALANCE), KeyboardButton(text=BTN_HELP)]]
        placeholder = (
            "📸 Кинь фото задачи (админ — безлимит)" if is_admin
            else "📸 Кинь фото или ✍️ напиши условие"
        )

    return ReplyKeyboardMarkup(
        keyboard=keyboard,
        resize_keyboard=True,
        input_field_placeholder=placeholder,
        is_persistent=True,
    )


def packages_keyboard() -> InlineKeyboardMarkup:
    """Inline-выбор пакета задач (callback buy:<key>). Кнопка — «N задач · M⭐»."""
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text=f"{p.title} · {p.stars}⭐",
            callback_data=f"buy:{p.key}",
        )]
        for p in CREDIT_PACKAGES
    ])


def mode_choice_keyboard(token: str) -> InlineKeyboardMarkup:
    """Inline-выбор режима перед решением (callback mode:<token>:<standard|premium>)."""
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text=f"⚡ Стандарт · {settings.standard_cost} кредит",
            callback_data=f"mode:{token}:standard",
        )],
        [InlineKeyboardButton(
            text=f"💎 Премиум · {settings.premium_cost} кредитов",
            callback_data=f"mode:{token}:premium",
        )],
    ])


def solution_keyboard(token: str, allow_resolve: bool = True) -> InlineKeyboardMarkup | None:
    """Под решением никаких кнопок: ни LaTeX, ни «Перерешать».

    Сигнатура и сам файл оставлены для обратной совместимости импортов; функция
    всегда возвращает None.
    """
    return None


def task_choice_keyboard(token: str, task_ids: list[str]) -> InlineKeyboardMarkup:
    """Inline-выбор: какую из нескольких задач на фото решить.

    callback_data = "pick:{token}:{index}" — index указывает на task_ids[index],
    сами номера хранятся в Redis под token (в callback_data не влезут много).
    """
    rows = []
    row = []
    for i, tid in enumerate(task_ids):
        row.append(InlineKeyboardButton(text=f"№{tid}", callback_data=f"pick:{token}:{i}"))
        if len(row) == 3:          # по 3 кнопки в ряд
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    return InlineKeyboardMarkup(inline_keyboard=rows)
