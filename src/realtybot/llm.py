"""DeepSeek: перевод + извлечение полей одним проходом, под жёстким лимитом 1 юань."""
from __future__ import annotations

import json
import logging
import math

import httpx

from .config import LLM_HARD_CAP_CNY, LLM_PRICE_IN_CNY_PER_M, LLM_PRICE_OUT_CNY_PER_M, settings
from .storage import Store

log = logging.getLogger(__name__)


class BudgetExceeded(RuntimeError):
    pass


SYSTEM_PROMPT = """Ты обрабатываешь объявления об аренде квартир в Белграде.

Задача: перевести на русский и извлечь поля. Отвечай строго JSON без пояснений.

Поля:
- title_ru: короткий заголовок, до 70 символов, без эмодзи. Переводи, не оставляй сербский.
- description_ru: 2-4 предложения по существу, без воды и рекламы, до 500 символов
- infostan_eur: месячные коммунальные (infostan, režije, troškovi, komunalije) в евро, число или null.
  RSD переводи по курсу 117 RSD = 1 EUR. Если написано "по счёту"/"po potrošnji" — null.
- deposit_eur: депозит в евро, число или null
- min_term_months: минимальный срок аренды в месяцах, целое или null
- furnished: true/false/null
- pets_allowed: true/false/null
- available_from: если "odmah", "useljivo" — строка "Сразу"; если дата — дата; иначе null
- seller: "owner", если сдаёт собственник (vlasnik, bez posrednika, direktno od vlasnika);
  "agency", если агентство (agencija, provizija, reg. br.); иначе "unknown"

Термины переводи по смыслу, а не по словарю:
- PVC stolarija — пластиковые окна (стеклопакеты)
- alu stolarija — алюминиевые стеклопакеты
- drvena stolarija — деревянные окна
- CG, centralno grejanje — центральное отопление
- EG, etažno grejanje — автономное отопление
- TA peć — теплоаккумуляционная печь (ТА-печь)
- norveški radijatori — электрические конвекторы (норвежские радиаторы)
- infostan — коммунальные платежи (Инфостан)
- odmah useljiv — готово к заселению, свободно сразу
- kućni ljubimci — домашние животные
- agencijska provizija — комиссия агентства

Не выдумывай. Если данных нет — null."""


def _as_float(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _normalize(data) -> dict:
    """LLM может вернуть список, строки вместо чисел или "false" строкой — приводим к типам."""
    if not isinstance(data, dict):
        return {}
    out: dict = {}

    title = data.get("title_ru")
    if isinstance(title, str) and title.strip():
        out["title_ru"] = title.strip()[:200]

    description = data.get("description_ru")
    if isinstance(description, str) and description.strip():
        out["description_ru"] = description.strip()[:1000]

    for key in ("infostan_eur", "deposit_eur"):
        value = _as_float(data.get(key))
        if value is not None and 0 <= value <= 100000:
            out[key] = value

    months = _as_float(data.get("min_term_months"))
    if months is not None and 0 < months <= 60:
        out["min_term_months"] = int(months)

    for key in ("furnished", "pets_allowed"):
        value = data.get(key)
        if isinstance(value, bool):
            out[key] = value
        elif isinstance(value, str) and value.strip().lower() in ("true", "yes", "da", "1"):
            out[key] = True
        elif isinstance(value, str) and value.strip().lower() in ("false", "no", "ne", "0"):
            out[key] = False

    available = data.get("available_from")
    if isinstance(available, str) and available.strip():
        out["available_from"] = available.strip()[:40]

    seller = data.get("seller")
    if isinstance(seller, str) and seller.strip().lower() in ("owner", "agency", "unknown"):
        out["seller"] = seller.strip().lower()

    return out


class LLMClient:
    def __init__(self, store: Store, api_key: str | None = None, mock: bool | None = None):
        self.store = store
        self.api_key = api_key if api_key is not None else settings.deepseek_key
        self.mock = settings.mock_llm if mock is None else mock

    # --- бюджет -------------------------------------------------------

    def spent(self) -> float:
        return self.store.total_spend()

    def remaining(self) -> float:
        return round(LLM_HARD_CAP_CNY - self.spent(), 4)

    def _estimate_cost(self, text: str) -> float:
        tokens_in = max(1, len(text) // 3) + 350  # + системный промпт
        tokens_out = 220
        return (tokens_in * LLM_PRICE_IN_CNY_PER_M + tokens_out * LLM_PRICE_OUT_CNY_PER_M) / 1_000_000

    # --- вызов --------------------------------------------------------

    def enrich(self, text: str, force: bool = False) -> dict:
        if self.mock and not force:
            return {
                "title_ru": None,
                "description_ru": None,
                "infostan_eur": None,
                "deposit_eur": None,
                "min_term_months": None,
                "furnished": None,
                "pets_allowed": None,
                "available_from": None,
                "_mock": True,
            }

        estimate = self._estimate_cost(text)
        if self.spent() + estimate > LLM_HARD_CAP_CNY:
            raise BudgetExceeded(
                f"лимит {LLM_HARD_CAP_CNY} CNY исчерпан: потрачено {self.spent():.4f}, "
                f"нужно ещё ~{estimate:.4f}"
            )

        payload = {
            "model": settings.deepseek_model,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": text[:6000]},
            ],
            "response_format": {"type": "json_object"},
            "temperature": 0.1,
            "max_tokens": 600,
        }
        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}

        # резервируем оценку до запроса: если ответ потеряется, расход всё равно учтён
        row_id = self.store.add_spend(settings.deepseek_model, 0, 0, estimate)
        try:
            with httpx.Client(timeout=60) as client:
                resp = client.post(
                    f"{settings.deepseek_base}/chat/completions", json=payload, headers=headers
                )
                resp.raise_for_status()
                data = resp.json()
        except Exception:
            raise  # резерв остаётся в llm_spend, лимит не обходится

        usage = data.get("usage", {})
        tokens_in = int(usage.get("prompt_tokens", 0))
        tokens_out = int(usage.get("completion_tokens", 0))
        if tokens_in:
            cost = (
                tokens_in * LLM_PRICE_IN_CNY_PER_M + tokens_out * LLM_PRICE_OUT_CNY_PER_M
            ) / 1_000_000
            self.store.update_spend(row_id, tokens_in, tokens_out, cost)

        content = data["choices"][0]["message"]["content"]
        try:
            return _normalize(json.loads(content))
        except (json.JSONDecodeError, KeyError):
            log.warning("LLM вернул не JSON: %s", str(content)[:200])
            return {}
