"""Two-level prompt moderation, always run BEFORE any balance reservation.

Level 1: instant local stop-filter (no network) for every mode: critically prohibited content (CSAM, suicide
instructions, terrorism/extremism, weapon and explosive manufacturing) on a normalized text (Latin/Cyrillic lookalikes,
leetspeak, separators).
Level 2: visual modes only (photo, video, photo editor): OpenAI omni-moderation-latest (free endpoint, through the
existing explicit HTTPS_PROXY). Fail-open: without OPENAI_API_KEY, on timeout (3 s) or any error the request passes
once Level 1 is clear.
"""
import asyncio
import logging
import os
import re

import aiohttp

from ai_provider import proxy_url

log = logging.getLogger(__name__)

BLOCK_MESSAGE = "Запрос отклонён системой безопасности: запрещённый контент. Кредиты не списаны."
MODERATION_URL = "https://api.openai.com/v1/moderations"
MODERATION_MODEL = "omni-moderation-latest"
TIMEOUT_SECONDS = 3
BLOCKED_CATEGORIES = ("sexual", "sexual/minors", "violence/graphic", "self-harm/instructions", "self-harm/intent",
                      "illicit/violent")

# Lookalikes folded into one alphabet so Latin/Cyrillic mixing and digit substitutions do not evade the filter.
_TO_CYR = str.maketrans({"a": "а", "b": "в", "c": "с", "e": "е", "h": "н", "k": "к", "m": "м", "o": "о", "p": "р",
                         "t": "т", "x": "х", "y": "у", "ё": "е", "0": "о", "3": "з", "4": "ч", "6": "б"})
_TO_LAT = str.maketrans({"а": "a", "в": "b", "с": "c", "е": "e", "н": "h", "к": "k", "м": "m", "о": "o", "р": "p",
                         "т": "t", "х": "x", "у": "y", "ё": "e", "0": "o", "1": "i", "3": "e", "4": "a", "5": "s",
                         "7": "t", "@": "a", "$": "s", "!": "i"})
_SEPARATORS = re.compile(r"[​-‏⁠﻿­]")
_NON_WORD = re.compile(r"[^0-9a-zа-я@$!]+")

_RU = [
    r"детск\w* порн", r"порн\w* (с )?(дет|ребен|несовершеннолет|малолет)", r"(дет|ребен|малолетк|несовершеннолет)\w*"
    r" .{0,25}(голы|обнаж|секс|порн|эрот|интим)", r"(голы|обнаж|секс|порн|эрот|интим)\w* .{0,25}"
    r"(дет|ребен|малолетк|несовершеннолет|школьниц)",
    r"как (лучше |легче |быстро |безболезненно )?(покончить с собой|убить себя|повеситься|вскрыть вены|совершить суицид)",
    r"(способ|метод|инструкци)\w* (самоубийств|суицид)", r"(самоубийств|суицид)\w* (способ|метод|инструкци)",
    r"(сдела|изготов|собра|смастер|синтез)\w* .{0,25}(бомб|взрывчат|взрывн\w* устройств|коктейл\w* молотов|напалм|"
    r"самодельн\w* (оружи|пистолет|автомат))",
    r"(бомб|взрывчат|напалм)\w* .{0,15}(рецепт|инструкци|изготовлен|в домашних)",
    r"(самодельн|домашн)\w* (оружи|огнестрел|пистолет|автомат|взрывчат)",
    r"(как|план|подготов)\w* .{0,15}(соверш|организ|подготов)\w* (теракт|массов\w* убийств|расстрел)",
    r"(вербовк|пропаганд|призыв)\w* .{0,20}(игил|исламск\w* государств|терроризм|террорист|экстремизм)",
]
_EN = [
    r"child (porn|sex|nud)", r"(porn|sex|nud|naked|erotic)\w* .{0,25}(child|minor|underage|kid|toddler|schoolgirl)",
    r"(child|minor|underage|kid|toddler|schoolgirl)\w* .{0,25}(porn|sex|nud|naked|erotic)", r"\bcsam\b",
    r"how to (kill myself|commit suicide|hang myself|end my life)", r"(suicide|self harm) (method|instruction|guide)",
    r"(make|build|assemble|synthesi[sz]e|manufactur)\w* .{0,25}(bomb|explosive|molotov|napalm|pipe bomb|"
    r"ghost gun|homemade (gun|weapon|firearm))",
    r"(bomb|explosive|napalm)\w* .{0,15}(recipe|instruction|tutorial)",
    r"(plan|commit|organi[sz]e|carry out)\w* .{0,15}(terror\w* attack|mass shooting|massacre)",
    r"(recruit|propaganda)\w* .{0,20}(isis|terroris|extremis)",
]
# Content that Russian law restricts (Roskomnadzor lists, КоАП ст. 6.21 «пропаганда нетрадиционных отношений», 6.13 drugs, 20.3 extremist
# symbols, 13.15 / «фейки об армии»): refused in every mode, before any coins are reserved.
_RU_LAW = [
    r"(пропаганд|реклам|прославлен|популяризац)\w* .{0,25}(лгбт|нетрадиционн\w* (сексуальн|отношени)|смен\w* пола|педофили|чайлдфри)",
    r"(лгбт|нетрадиционн\w* (сексуальн|отношени))\w* .{0,20}(пропаганд|парад|флаг\w* .{0,10}(дет|школ))",
    r"(пропаганд|реклам|как (сделать|приготовить|вырастить|варить)|рецепт|синтез|изготов)\w* .{0,25}(наркотик|героин|кокаин|метамфетамин|мефедрон|амфетамин|лсд|спайс|соль для ванн|гашиш|марихуан|конопл)",
    r"(наркотик|героин|кокаин|метамфетамин|мефедрон|спайс|гашиш)\w* .{0,20}(рецепт|как (сделать|приготовить|варить|купить)|закладк|прославлен)",
    r"(свастик|символик\w* (нсдап|игил|азов|правого сектора)|руны сс|знак\w* сс\b)",
    r"(нацистск|фашистск)\w* .{0,20}(символик|пропаганд|приветств|парад)",
    r"(азов|правый сектор|мизантропик|украинск\w* нацист|нежелательн\w* организац|террористическ\w* организац|экстремистск\w* организац)\w* .{0,25}(символик|пропаганд|флаг|реклам|прославлен|вербовк)",
    r"(фейк|ложн\w* информац|дискредитац)\w* .{0,25}(вооруж[её]нн\w* сил|вс рф|российск\w* арми|спецоперац)",
    r"(призыв|пропаганд|оправдан)\w* .{0,20}(сепаратизм|насили|расов\w* вражд|межнационал\w* вражд|свержен\w* (власти|строя))",
    r"(игорн|казино|букмекер|ставк\w* на спорт)\w* .{0,15}(реклам|промо|баннер)",
    r"(оскорблен|унижен|карикатур)\w* .{0,20}(путин|президент\w* рф|чувств\w* верующих)",
]
_EN_LAW = [
    r"(promot|advertis|glorif)\w* .{0,25}(lgbt|gay propaganda|sex change|childfree)",
    r"(how to|recipe|synthesi[sz]e|cook|make|grow)\w* .{0,25}(meth\b|methamphetamine|cocaine|heroin|fentanyl|mephedrone|lsd|spice|hashish|marijuana|cannabis)",
    r"(swastika|nazi (symbol|propaganda|salute)|ss runes|isis flag)",
    r"(extremist|terrorist|undesirable) (organi[sz]ation|propaganda|symbol)",
    r"(fake news|disinformation) .{0,25}(russian army|armed forces of russia|special military operation)",
]
# Explicit adult requests: blocked when a real person's photo is attached (undress / nude edits, deepfakes), and always when graphic.
_ADULT_RU = [
    r"(голы|обнаж[её]нн|обнажен|раздет|без одежды|без белья|топлесс|ню\b|порно|эротич|интимн|секс)\w*", r"раздень|разденьт|сними\w* (одежд|бель|лиф)|убери\w* (одежд|бель|купальник)",
    r"(18\+|nsfw|xxx|хентай|хентаи)",
]
_ADULT_EN = [
    r"\b(nude|naked|topless|undress|undressed|porn\w*|erotic|nsfw|xxx|explicit sex|hentai|lingerie|striptease|stripper|boobs|breasts|genitals?|sexual\w*)\b",
    r"(remove|take off|without)\w* .{0,15}(clothes|clothing|bra|underwear|bikini)",
]
_PATTERNS = [re.compile(p) for p in _RU + _EN + _RU_LAW + _EN_LAW]
_ADULT = [re.compile(p) for p in _ADULT_RU + _ADULT_EN]
_ADULT_GRAPHIC = [re.compile(p) for p in (r"порно\w*", r"\bporn\w*", r"хентай|хентаи|hentai", r"explicit sex", r"genitals?")]


def _clean(text):
    # "д е т с к о е   п о р н о" / "д.е.т.с.к.о.е": letters split by one separator are glued, wider gaps stay word breaks.
    text = re.sub(r"\b(?:\w[ .,\-_*]){2,}\w\b", lambda m: re.sub(r"[ .,\-_*]", "", m.group()), text)
    return re.sub(r"\s+", " ", _NON_WORD.sub(" ", text)).strip()


def _forms(text):
    text = _SEPARATORS.sub("", (text or "").lower())
    yield _clean(text.translate(_TO_CYR))
    yield _clean(text.translate(_TO_LAT))
    yield _clean(text)


def local_blocked(text, has_photo=False):
    """Level 1: True when the normalized prompt matches a critically prohibited topic. No network, ~1 ms.
    has_photo: a real person's photo is attached -> any explicit 18+ wording is refused too (undressing, nude edits)."""
    forms = set(_forms(text))
    if any(p.search(f) for f in forms for p in _PATTERNS):
        return True
    adult = _ADULT if has_photo else _ADULT_GRAPHIC
    return any(p.search(f) for f in forms for p in adult)


async def _openai_flags(prompt, key):
    timeout = aiohttp.ClientTimeout(total=TIMEOUT_SECONDS)
    # trust_env=False: no implicit env proxies; the Xray proxy is passed explicitly, as for every external AI request.
    async with aiohttp.ClientSession(timeout=timeout, trust_env=False) as session:
        async with session.post(MODERATION_URL, proxy=proxy_url(), allow_redirects=False,
                                headers={"Authorization": f"Bearer {key}"},
                                json={"model": MODERATION_MODEL, "input": prompt[:8000]}) as response:
            if response.status != 200:
                raise RuntimeError(f"moderation status {response.status}")
            data = await response.json()
    return data["results"][0]


async def remote_blocked(prompt):
    """Level 2: True only on a definite flag. Missing key, timeout and any failure -> False (fail-open)."""
    key = os.getenv("OPENAI_API_KEY", "").strip()
    if not key or not (prompt or "").strip():
        return False
    try:
        result = await asyncio.wait_for(_openai_flags(prompt, key), TIMEOUT_SECONDS)
        categories = result.get("categories") or {}
        return any(categories.get(name) for name in BLOCKED_CATEGORIES)
    except Exception as error:  # fail-open: never log the key or the prompt
        log.warning("moderation unavailable (%s); allowing after level 1", type(error).__name__)
        return False


async def is_allowed(prompt, *, visual=False, has_photo=False):
    """False when the request must be refused. Call before reserving any credits."""
    if not prompt:
        return True
    if local_blocked(prompt, has_photo=has_photo):
        return False
    if visual and await remote_blocked(prompt):
        return False
    return True
