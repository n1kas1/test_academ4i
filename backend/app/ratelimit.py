"""Rate limit + кредитная квота + админ-bypass.

Админы (settings.admin_usernames_set) обходят все лимиты — безлимит решений.
"""
from dataclasses import dataclass
from datetime import datetime, timezone, timedelta
from typing import Optional

# Daily cap считается по московским суткам — бот для москвичей.
MSK = timezone(timedelta(hours=3))

from loguru import logger
from sqlalchemy import select, text

from app.config import settings
from app.core.db import get_session
from app.core.redis import get_redis
from app.models import User


# === Rate limit (через Redis) ===

RATE_LIMIT_REQUESTS = 20            # 20 запросов
RATE_LIMIT_WINDOW_SEC = 60          # за 60 секунд


async def check_rate_limit(telegram_id: int) -> bool:
    """True если можно. False если превысил."""
    redis = get_redis()
    key = f"rl:user:{telegram_id}"

    count = await redis.incr(key)
    if count == 1:
        await redis.expire(key, RATE_LIMIT_WINDOW_SEC)

    if count > RATE_LIMIT_REQUESTS:
        logger.warning(f"Rate limit hit: user={telegram_id} count={count}")
        return False
    return True


# === Free cap (free-mode защита от абьюза; период — ISO-неделя в МСК) ===
# Квота сбрасывается в понедельник 00:00 МСК (граница ISO-недели). Каждая неделя —
# свой Redis-ключ, поэтому корректность не зависит от TTL (TTL только чистит память).
_FREE_CAP_TTL_SEC = 8 * 24 * 3600  # чуть больше недели — бакет переживает свою ISO-неделю + запас


def _free_cap_key(telegram_id: int, now: Optional[datetime] = None) -> str:
    # Ключ по ISO-неделе в МСК. `now` — для тестируемости (по умолчанию текущее МСК).
    now = now or datetime.now(MSK)
    iso = now.isocalendar()  # (ISO-year, ISO-week, weekday); ISO-year ≠ календарный у границ
    return f"freecap:{telegram_id}:{iso[0]}W{iso[1]:02d}"


async def get_free_used(telegram_id: int) -> int:
    """Сколько решений юзер использовал за текущую ISO-неделю (МСК). Read-only."""
    raw = await get_redis().get(_free_cap_key(telegram_id))
    return int(raw or 0)


async def check_free_cap(telegram_id: int, cap: int, username: Optional[str] = None) -> tuple[bool, int]:
    """Проверить можно ли ещё решить на этой неделе (БЕЗ инкремента).

    Возвращает (ok, used). Админ → (True, 0). Инкремент — `bump_free_used` после
    успешной доставки (как consume_credits).
    """
    if is_admin(username):
        return True, 0
    used = await get_free_used(telegram_id)
    return (used < cap), used


async def bump_free_used(telegram_id: int, username: Optional[str] = None) -> int:
    """Инкрементировать недельный счётчик. Вызывать после успешного solve."""
    if is_admin(username):
        return 0
    redis = get_redis()
    key = _free_cap_key(telegram_id)
    n = await redis.incr(key)
    if n == 1:
        await redis.expire(key, _FREE_CAP_TTL_SEC)
    return n


# Исходы биллинга одного решения в free-mode (как тратить «за что считать»):
BILLING_ADMIN = "admin"     # админ — безлимит, ничего не списываем
BILLING_FREE = "free"       # в пределах недельного лимита — бесплатно (bump счётчика)
BILLING_CREDIT = "credit"   # лимит исчерпан, есть кредиты — списываем за задачу
BILLING_PAYWALL = "paywall" # лимит исчерпан, кредитов нет — показать покупку
BILLING_LIMIT = "limit"     # лимит исчерпан, paywall выключен — «приходи позже»


def decide_free_billing(
    used: int,
    cap: int,
    credits: int,
    *,
    paywall_enabled: bool,
    is_admin: bool,
    cost: int,
) -> str:
    """Чистое решение: как тарифицировать ОЧЕРЕДНОЕ решение в free-mode.

    Без I/O — вся логика freemium в одном тестируемом месте. Возвращает один из
    BILLING_* . `used` — сколько решений уже сделано за период (до текущего),
    `cap` — бесплатный лимит на период, `cost` — цена платного решения в кредитах.
    """
    if is_admin:
        return BILLING_ADMIN
    if used < cap:
        return BILLING_FREE
    # Бесплатный лимит периода исчерпан.
    if not paywall_enabled:
        return BILLING_LIMIT          # промо-режим: блокируем до сброса лимита
    if credits >= cost:
        return BILLING_CREDIT         # есть кредиты — решаем платно
    return BILLING_PAYWALL            # кредитов нет — предлагаем купить


# === Per-user inflight lock (защита кошелька от ретраев юзера) ===
#
# Кейс: юзер шлёт задачу, не получает ответ за минуту (provider lag), шлёт
# повторно — каждый retry это новый pipeline (haiku-gate + embedding + DeepSeek).
# Каждый из них тратит токены даже при зависании ответа. Сейчас 5 ретраев = 5×
# оплата. Лок per-user не пускает второй pipeline пока первый не вернулся.
#
# TTL должен ПРЕВЫШАТЬ реальный worst-case одного solve, иначе лок протухает
# посреди обработки → ретрай юзера стартует второй pipeline → ДВОЙНОЕ списание
# (credit/daily) + двойная оплата провайдеру. Worst-case фото-пути: OCR (Sonnet,
# SDK-таймаут) + Gemini 120с + цепочка _render_with_autofix (pdflatex×N + _solver_fix +
# _solver_plain). По нормальному завершению release_inflight() в finally снимает лок
# сразу, так что высокий TTL влияет только как backstop при краше процесса.
# СЛЕДУЕТ (follow-up): ограничить весь solve общим asyncio.timeout < этого TTL и
# задать явный таймаут OCR (сейчас дефолт SDK ~600с) — тогда инвариант жёсткий.
INFLIGHT_LOCK_TTL_SEC = 300


async def try_acquire_inflight(telegram_id: int) -> bool:
    """SET NX EX — атомарно захватить лок. False = у юзера уже идёт обработка."""
    redis = get_redis()
    ok = await redis.set(
        f"inflight:user:{telegram_id}", "1",
        nx=True, ex=INFLIGHT_LOCK_TTL_SEC,
    )
    return bool(ok)


async def release_inflight(telegram_id: int) -> None:
    """Снять лок сразу после завершения pipeline (успех/ошибка/таймаут — любой исход).

    НИКОГДА не бросает наружу: если Redis флапнёт ровно в finally — мы:
    1) замаскируем основное исключение из try-блока (Python переплетёт chain),
    2) оставим лок висеть до TTL=120с — юзер 2 минуты будет получать «ещё решаю»
       при том что pipeline уже завершился.
    Логируем и проглатываем. Лок в худшем случае истечёт сам по TTL.
    """
    try:
        await get_redis().delete(f"inflight:user:{telegram_id}")
    except Exception as e:
        logger.warning(f"release_inflight({telegram_id}) failed (non-fatal): {e}")


# === Админ-чек ===

def is_admin(username: Optional[str]) -> bool:
    """Админ → безлимит. Чек по username (case-insensitive, без @)."""
    if not username:
        return False
    return username.lower().lstrip("@") in settings.admin_usernames_set


# === Пользователь ===

async def get_or_create_user(
    telegram_id: int,
    username: Optional[str] = None,
    first_name: Optional[str] = None,
    last_name: Optional[str] = None,
    language_code: Optional[str] = None,
) -> User:
    """Получить юзера или создать. Обновляет username/имя если изменились."""
    async with get_session() as session:
        stmt = select(User).where(User.telegram_id == telegram_id)
        user = (await session.execute(stmt)).scalar_one_or_none()
        if user is None:
            # Новому юзеру — trial-кредиты (один раз, при создании). В freemium
            # trial_credits=0 (см. config): бонуса нет, у всех 5/день бесплатно.
            user = User(
                telegram_id=telegram_id,
                username=username,
                first_name=first_name,
                last_name=last_name,
                language_code=language_code,
                credits=settings.trial_credits,
            )
            session.add(user)
            await session.commit()
            await session.refresh(user)
            trial_note = f" (trial +{settings.trial_credits} credits)" if settings.trial_credits else ""
            logger.info(f"New user: {telegram_id} @{username}{trial_note}")
        else:
            changed = False
            if username and user.username != username:
                user.username = username
                changed = True
            if first_name and user.first_name != first_name:
                user.first_name = first_name
                changed = True
            if last_name and user.last_name != last_name:
                user.last_name = last_name
                changed = True
            if changed:
                await session.commit()
        return user


# === Кредитная квота ===

@dataclass
class CreditStatus:
    """Баланс кредитов юзера для UI и проверок."""
    credits: int = 0
    is_admin: bool = False

    def can_afford(self, cost: int) -> bool:
        return self.is_admin or self.credits >= cost


async def get_credit_status(telegram_id: int, username: Optional[str] = None) -> CreditStatus:
    """Текущий баланс кредитов (админ → безлимит)."""
    if is_admin(username):
        return CreditStatus(is_admin=True)
    async with get_session() as session:
        user = (await session.execute(
            select(User).where(User.telegram_id == telegram_id)
        )).scalar_one_or_none()
        return CreditStatus(credits=(user.credits if user else 0))


async def consume_credits(telegram_id: int, cost: int, username: Optional[str] = None) -> bool:
    """Атомарно списать `cost` кредитов и инкрементировать total_solved.

    Возвращает True если списано, False если не хватило. Условие `credits >= cost`
    в самом UPDATE + блокировка строки → параллельные запросы не уводят в минус.
    Админ → безлимит: ничего не списываем, всегда True.
    """
    if is_admin(username):
        return True
    sql = text("""
        UPDATE users
        SET credits = credits - :cost,
            total_solved = total_solved + 1
        WHERE telegram_id = :tg AND credits >= :cost
        RETURNING credits
    """)
    async with get_session() as session:
        row = (await session.execute(sql, {"tg": telegram_id, "cost": cost})).first()
        await session.commit()
    if row is not None:
        logger.info(f"Credits -{cost} for {telegram_id}, left={row[0]}")
        return True
    logger.info(f"Insufficient credits for {telegram_id} (need {cost})")
    return False


# === Начисление кредитов (после оплаты пакета) ===

async def _apply_credits(session, telegram_id: int, amount: int) -> int:
    """Начислить credits в рамках переданной сессии. Коммитит вызывающий."""
    stmt = select(User).where(User.telegram_id == telegram_id)
    user = (await session.execute(stmt)).scalar_one_or_none()
    if user is None:
        user = User(telegram_id=telegram_id, credits=amount)
        session.add(user)
        await session.flush()
        return amount
    user.credits += amount
    await session.flush()
    return user.credits


async def add_credits(telegram_id: int, amount: int, session=None) -> int:
    """Начислить N кредитов юзеру (после оплаты пакета). Возвращает новое значение credits.

    Если передана session — работает в ней без коммита (коммитит вызывающий,
    чтобы начисление было атомарно с записью платежа). Иначе — своя транзакция.
    """
    if session is not None:
        return await _apply_credits(session, telegram_id, amount)
    async with get_session() as s:
        result = await _apply_credits(s, telegram_id, amount)
        await s.commit()
        logger.info(f"Credits +{amount} for {telegram_id}, total={result}")
        return result
