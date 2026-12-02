"""DeepSeek: перевод + извлечение полей одним проходом, под жёстким лимитом 1 юань."""
from __future__ import annotations

import json
import logging

import httpx

from .config import LLM_HARD_CAP_CNY, LLM_PRICE_IN_CNY_PER_M, LLM_PRICE_OUT_CNY_PER_M, settings
from .storage import Store

log = logging.getLogger(__name__)


class BudgetExceeded(RuntimeError):
    pass


SYSTEM_PROMPT = """Ты обрабатываешь объявления об аренде квартир в Белграде.

Задача: перевести на русский и извлечь поля. Отвечай строго JSON без пояснений.

Поля:
- title_ru: короткий заголовок, до 70 символов, без эмодзи
- description_ru: 2-4 предложения по существу, без воды и рекламы, до 500 символов
- infostan_eur: месячные коммунальные (infostan, režije, troškovi, komunalije) в евро, число или null.
  RSD переводи по курсу 117 RSD = 1 EUR. Если написано "по счёту"/"po potrošnji" — null.
- deposit_eur: депозит в евро, число или null
- min_term_months: минимальный срок аренды в месяцах, целое или null
- furnished: true/false/null
- pets_allowed: true/false/null
- available_from: "odmah", дата или null

Не выдумывай. Если данных нет — null."""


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
        with httpx.Client(timeout=60) as client:
            resp = client.post(
                f"{settings.deepseek_base}/chat/completions", json=payload, headers=headers
            )
            resp.raise_for_status()
            data = resp.json()

        usage = data.get("usage", {})
        tokens_in = int(usage.get("prompt_tokens", 0))
        tokens_out = int(usage.get("completion_tokens", 0))
        cost = (
            tokens_in * LLM_PRICE_IN_CNY_PER_M + tokens_out * LLM_PRICE_OUT_CNY_PER_M
        ) / 1_000_000
        self.store.add_spend(settings.deepseek_model, tokens_in, tokens_out, cost)

        content = data["choices"][0]["message"]["content"]
        try:
            return json.loads(content)
        except json.JSONDecodeError:
            log.warning("LLM вернул не JSON: %s", content[:200])
            return {}
