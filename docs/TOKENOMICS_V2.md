# GPTStudio — Токеномика V2.1

V2.1 заменяет шкалу V2 (0.50 ₽ / 🪙). Код: `pricing.py`, `models_catalog.py`, `provider_prices.py`, `payments.py`, `database.py`.

## Валюта
- Интерфейсная валюта: **Кредиты (🪙)**. Базовая выручка: **0.10 ₽ / 🪙** (**10 🪙 = 1 ₽**).

## Курс и резервы
- Курс USD/RUB — ЦБ РФ (`https://www.cbr-xml-daily.ru/daily_json.js`), кэш в Redis на **6 часов**; при недоступности — последнее сохранённое значение, иначе fallback **85.0**.
- **+3.5 %** на реальный спред конвертации в USDT/USD (`CBR_USD * 1.035`).
- Резервы: **5.5 %** комиссия шлюзов + **15 %** буфер волатильности.

## Формула цены
```
credits = ceil( (API_USD * (CBR_USD * 1.035) * 1.055 * 1.15) / ((1 - margin) * 0.10) )
```
Цена всегда считается на сервере; клиент только показывает её.

## Сбалансированная матрица маржи (5 уровней)
| Категория (`pricing.MARGINS`) | Маржа | Минимум за запрос | Модели |
|---|---|---|---|
| `mass_text` — массовый текст | **78 %** | **10 🪙** (1.00 ₽) | Claude Haiku 5.5, DeepSeek V4, DeepSeek V4.1 Flash, Gemini 4 Neon, Qwen 4 35B, Perplexity Sonar |
| `flagship_text` — флагманский текст | **68 %** | **35 🪙** (3.50 ₽) | Claude Sonnet 5.5, Claude Fable 5.2, Claude Opus 5.5, GPT-4o, GPT Astra 6.3, GPT Sol 6.2, DeepSeek R1 Логика, Qwen 4 Max, Perplexity Sonar Pro |
| `image` — «локомотив», базовые изображения | **63 %** | — (популярные ≈ 75–100 🪙 = 7.50–10.00 ₽) | Nano Banana Lite, Nano Banana 2, Seedream 5.0, FLUX 1 Dev, FLUX 3.1, FLUX 3.1 Fast, GPT Image 2.6 Flash, Kling Image O3, Grok Imagine Image 2.0 |
| `image_pro` — флагманские изображения | **68 %** | — (≈ 130–200 🪙 = 13.00–20.00 ₽) | Nano Banana 3, Nano Banana Pro, Seedream 5.5, GPT Image 2 |
| `video` | **48 %** | — | Veo 3.1 Lite / Fast / 3.1, HappyWan 4.0, Wan 3.0, Seedance 2.5 (+ Flash), Hailuo, Kling 2.1 / 4.0, Runway Gen-4.5, Grok Imagine Video 1.5 / Lite |
| `music`, `voice` | **68 %** | — | Suno, ACE-Step, MiniMax Music, Озвучка текста, Клонирование голоса |

Минимум применяется к цене запроса после округления вверх (`pricing.CATEGORY_MIN`); для остальных категорий действует общий пол в 1 🪙.
Базовые `API_USD` (fallback, когда провайдер не отдаёт цену) — оценки, их нужно сверять со счетами провайдеров. Реальная цена = `max(живой тариф, fallback)`: живой тариф может только поднять цену, но не опустить её ниже fallback.

## Раздельные балансы
- `paid_credits` — купленные, несгораемые.
- `bonus_credits` — приветственный бонус **250 🪙** (эквивалент 25 ₽), бессрочный; платит только массовый текст (`mass_text`).
- Порядок списания: сначала `bonus_credits`, затем `paid_credits`.
- Флагманский текст, изображения, видео, музыка и голос — **только `paid_credits`**; при нехватке бот просит пополнить основной баланс.
- `wallets.balance` = `paid_credits + bonus_credits` (совместимость со старым кодом и ledger).

## Пакеты пополнения (1 ⭐ ≈ 1.20 ₽ чистыми)
| Кредиты | Рубли | Telegram Stars |
|---|---|---|
| 1 000 🪙 | 100 ₽ | 85 ⭐ |
| 2 600 🪙 | 250 ₽ | 210 ⭐ |
| 5 300 🪙 | 500 ₽ | 420 ⭐ |
| 11 000 🪙 | 1 000 ₽ | 840 ⭐ |
| 28 500 🪙 | 2 500 ₽ | 2 090 ⭐ |

Списывается сумма в Stars; рубли показываются как ориентир. Ключи пакетов: `p1000`, `p2600`, `p5300`, `p11000`, `p28500`.

## Живая сверка с провайдерами (раз в 6 часов)
`provider_prices.fetch_live_provider_prices()` — единый снимок `{cbr_usd, synced_at, openrouter, fal, kie, errors}` в Redis (TTL 6 ч, плюс последний удачный снимок без TTL; при сетевой ошибке провайдера берутся его последние сохранённые значения).
- **OpenRouter** — `GET https://openrouter.ai/api/v1/models?output_modalities=all`: `pricing.prompt`, `pricing.completion`, `pricing.image` (USD) по slug модели.
- **Fal.ai** — `GET https://api.fal.ai/v1/models/pricing?endpoint_id=...` (`Authorization: Key $FAL_KEY`, пачки до 50 endpoint): `unit_price` и `unit` (`image` / `second` / `video`) в USD.
- **Kie.ai** — страница `https://kie.ai/pricing` (кредиты Kie × **$0.005**) и фактические `credits` завершённых задач (`credits * 0.005`, `provider_prices.kie_task_usd`).
- Все запросы идут через явный Xray-прокси (`HTTPS_PROXY`), ключи не логируются.

### Админ-панель
Раздел «Цены и курс ЦБ»: текущий `CBR_USD`, время последней синхронизации, кнопка **«Обновить цены по API и курсу ЦБ»** (`POST /api/admin/pricing/sync`, только администратор + CSRF) и таблица сверки: для каждой модели `API_USD` и 🪙 в каталоге против пересчитанных по живым тарифам; расхождение от 5 % подсвечивается. `GET /api/admin/pricing` отдаёт те же данные из кэша.

## Паттерн транзакций
`Reserve -> API -> Capture / Refund`
1. **Reserve**: до запроса замораживается минимум модели (из нужных балансов).
2. **API**: берётся `usage.cost` из ответа OpenRouter (иначе расчёт по токенам модели).
3. **Capture**: списывается итоговая цена по формуле (не ниже минимума категории; резерв добирается при необходимости), остаток резерва возвращается; фактический `API_USD` пишется в `ledger.api_usd`.
4. **Refund**: при любой ошибке API или доставки резерв возвращается полностью.

Каждый текстовый ответ завершается строкой: `🪙 Списано: X кредитов • Баланс: Y кредитов`.
