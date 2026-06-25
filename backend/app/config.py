"""Настройки приложения. Грузим из .env через pydantic-settings."""
from dataclasses import dataclass

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # === Telegram ===
    telegram_bot_token: str
    telegram_webhook_secret: str = "change-me"
    webhook_domain: str = "academ4i.duckdns.org"

    @field_validator("telegram_webhook_secret")
    @classmethod
    def _check_webhook_secret(cls, v: str) -> str:
        """Fail-loud: не стартовать с предсказуемым/слабым секретом вебхука — иначе
        любой, зная дефолт 'change-me', слал бы поддельные апдейты на /webhook.
        Сгенерировать: python -c \"import secrets;print(secrets.token_urlsafe(32))\"."""
        if v in ("", "change-me") or len(v) < 16:
            raise ValueError(
                "TELEGRAM_WEBHOOK_SECRET не задан/слабый (нужно >=16 символов, не 'change-me')"
            )
        return v

    # === Anthropic (Claude) — через ProxyAPI ===
    anthropic_api_key: str
    anthropic_base_url: str = "https://api.proxyapi.ru/anthropic"
    claude_model: str = "claude-sonnet-4-6"
    claude_use_extended_thinking: bool = True
    # Haiku — дешёвая модель для лёгких задач (topic-gate, fix_latex). НЕ для OCR.
    ocr_model: str = "claude-haiku-4-5-20251001"
    # Vision-OCR условия задачи: Sonnet (≈2.6× дороже Haiku, но кратно меньше
    # галлюцинаций на формулах). ≈1₽ за OCR vs 0.4₽ у Haiku. Стоит того —
    # битый condition_text ломает всю цепочку решения, переплачивать на solve
    # в разы дороже потерянной точности.
    vision_ocr_model: str = "claude-sonnet-4-6"

    # === OpenAI — через ProxyAPI (для эмбеддингов и парсинга PDF) ===
    openai_api_key: str
    openai_base_url: str = "https://api.proxyapi.ru/openai/v1"
    embedding_model: str = "text-embedding-3-small"
    parser_model: str = "gpt-4o"

    # === DeepSeek (standard-режим) — через OpenAI-совместимый шлюз ProxyAPI ===
    # Шлюз маршрутизирует по префиксу модели (openrouter/<provider>/<model>).
    # Отличается от openai_base_url (тот — чистый OpenAI passthrough для эмбеддингов).
    deepseek_model: str = "openrouter/deepseek/deepseek-chat-v3.1"
    openai_compat_base_url: str = "https://openai.api.proxyapi.ru/v1"

    # === Gemini 2.5 Flash — основной солвер free-mode (быстрее DeepSeek в 3-5×) ===
    # Native Google-формат через ProxyAPI (не OpenAI-совместимый): URL вида
    # {base}/v1beta/models/{model}:generateContent?key=<api_key>. Тот же ProxyAPI
    # ключ что у openai (один ключ на все шлюзы ProxyAPI).
    gemini_model: str = "gemini-2.5-flash"
    gemini_base_url: str = "https://api.proxyapi.ru/google"
    # Какой солвер использовать в free-mode: "gemini" (быстро) или "deepseek" (медленно).
    # Менять через .env (FREE_MODE_SOLVER=deepseek), без редеплоя кода — для quick rollback.
    free_mode_solver: str = "gemini"

    @field_validator("free_mode_solver")
    @classmethod
    def _check_free_mode_solver(cls, v: str) -> str:
        """Fail-loud при typo в .env. Иначе при `FREE_MODE_SOLVER=deepseeek` (typo)
        роутер молча уходит в Gemini — админ думает что откатил, а проблема та же."""
        v = v.strip().lower()
        allowed = {"gemini", "deepseek"}
        if v not in allowed:
            raise ValueError(
                f"free_mode_solver must be one of {sorted(allowed)}, got '{v}'"
            )
        return v

    # === Postgres ===
    database_url: str
    supabase_url: str = ""
    supabase_key: str = ""
    supabase_project_ref: str = ""

    # === Redis ===
    redis_url: str = "redis://redis:6379/0"

    # === Тарифы ===
    # Бесплатный лимит: N задач на скользящее окно free_window_days дней.
    # Потолок жёсткий — накопления нет (антифарм): окно стартует при первой
    # бесплатной задаче и сбрасывается только спустя free_window_days.
    free_tasks_per_week: int = 2
    free_window_days: int = 7

    # Premium-подписка: безлимит на срок. Fair-use лимит в день — защита от
    # перерасхода (себестоимость ~7₽/задача): студенту 10/день фактически безлимит.
    premium_price_stars: int = 199
    premium_duration_days: int = 30
    premium_week_price_stars: int = 99
    premium_week_days: int = 7
    premium_daily_cap: int = 10        # макс. задач в сутки на Premium (UTC-сутки)

    # Пакеты — разовая покупка N задач (без срока, расходуются как credits).
    pack_price_stars: int = 79
    pack_tasks: int = 5
    pack_large_price_stars: int = 139
    pack_large_tasks: int = 10

    # === Credit-based pricing (новая модель) ===
    # Вес режимов — сколько кредитов списывается за одно решение.
    standard_cost: int = 3      # кредитов за одно решение (1 задача = 3 кредита); solver роутится по free_mode_solver (default Gemini)
    premium_cost: int = 10      # Sonnet 4.6 + extended thinking (vision) — пока не используется, ratio пересчитаем при возврате премиума
    # Бонус новому юзеру при создании. В freemium-модели 0: каждому даётся
    # free_weekly_cap бесплатно в неделю, дальше платно — без разового бонуса.
    # Можно вернуть бонус через .env (TRIAL_CREDITS=5), напр. для промо-акции.
    trial_credits: int = 0

    # === Free-mode (временная промо-модель: всё бесплатно, только DeepSeek) ===
    # Включи `free_mode=True` чтобы выключить весь paywall: фото/текст идут сразу
    # в DeepSeek, без выбора режима, без списания кредитов, без покупок в меню.
    # `free_mode=False` → credit-pricing активен (выбор режима, списания, пакеты).
    # Free cap per user (Redis-based, ISO-неделя МСК) — защита от абьюза без paywall.
    free_mode: bool = True
    free_weekly_cap: int = 5   # бесплатных решений в НЕДЕЛЮ (ISO-неделя МСК, сброс понедельник 00:00). Дальше — paywall (если тумблер включён).
    # Freemium-тумблер: при free_mode=True и free_paywall_enabled=True исчерпание
    # недельного лимита (free_weekly_cap) НЕ блокирует юзера, а показывает paywall —
    # дальше решаем за кредиты (1 задача = standard_cost кредитов). False (дефолт) →
    # промо-режим как раньше («приходи позже»). Управляется через .env без отката кода.
    free_paywall_enabled: bool = False
    # Принимаем только математику/физику. Haiku-гейт классифицирует входящий текст
    # (для фото — после OCR). Используем settings.ocr_model (Haiku).
    topic_gate_enabled: bool = True

    # === Админы (безлимит) — usernames через запятую без @ ===
    admin_usernames: str = "manag31"

    @property
    def admin_usernames_set(self) -> set[str]:
        return {u.strip().lower().lstrip("@") for u in self.admin_usernames.split(",") if u.strip()}

    # === Прочее ===
    env: str = "production"
    log_level: str = "INFO"
    sentry_dsn: str = ""

    @property
    def webhook_url(self) -> str:
        return f"https://{self.webhook_domain}/webhook"


settings = Settings()


# === Каталог пакетов кредитов (Telegram Stars) ===

@dataclass(frozen=True)
class CreditPackage:
    key: str        # внутренний идентификатор
    title: str      # отображаемое имя
    credits: int    # сколько кредитов начисляется
    stars: int      # цена в Telegram Stars
    payload: str    # invoice payload (идемпотентность платежа)


# Пакеты: title — сколько ЗАДАЧ получает юзер, credits = задачи × standard_cost (3).
# Цена в Stars фиксирована (одобрена пользователем); кредиты — внутренняя единица.
CREDIT_PACKAGES: list[CreditPackage] = [
    CreditPackage("p10",  "10 задач",  30,  29,   "academ4i_credits_p10"),
    CreditPackage("p15",  "15 задач",  45,  39,   "academ4i_credits_p15"),
    CreditPackage("p40",  "40 задач",  120, 89,   "academ4i_credits_p40"),
    CreditPackage("p100", "100 задач", 300, 199,  "academ4i_credits_p100"),
    CreditPackage("p300", "300 задач", 900, 499,  "academ4i_credits_p300"),
]

PACKAGES_BY_PAYLOAD: dict[str, CreditPackage] = {p.payload: p for p in CREDIT_PACKAGES}
