"""AI-тренер: психологический разбор метрик игрока через LLM с офлайн-fallback.

Если LLM_API_KEY не задан или запрос к API упал — отчёт строится на чистом
Python по правилам if/else, чтобы приложение работало без интернета и ключей.
"""

import json
import os

from dotenv import load_dotenv
from openai import OpenAI

from analyzer import analyze_player

load_dotenv()

PHASE_NAMES = {
    "opening": "дебют",
    "middlegame": "миттельшпиль",
    "endgame": "эндшпиль",
}

PHASE_NAMES_INS = {
    "opening": "дебюте",
    "middlegame": "миттельшпиле",
    "endgame": "эндшпиле",
}

def get_skill_level(acpl):
    """Уровень мастерства по индексу ошибок (ACPL)."""
    if acpl is None:
        return "Нет данных"
    if acpl <= 18:
        return "Уровень Гроссмейстера (GM, 2500+)"
    if acpl <= 28:
        return "Уровень Мастера (IM/FM, 2200–2500)"
    if acpl <= 42:
        return "КМС / Сильный клубный (1800–2200)"
    if acpl <= 60:
        return "Уверенный любитель (1400–1800)"
    if acpl <= 85:
        return "Базовый уровень (1000–1400)"
    return "Новичок (< 1000)"


def skill_summary(data):
    """Сводка уровней мастерства: в целом, по фазам и в спокойной игре/цейтноте."""
    lines = []
    overall = (data.get("burnout") or {}).get("overall_acpl")
    if overall is not None:
        lines.append(f"В целом по всем партиям: {get_skill_level(overall)} "
                     f"(потеря {overall / 100:.2f} пешки за ход).")
    for key in PHASE_NAMES:
        value = (data.get("phases") or {}).get(key)
        if value is not None:
            lines.append(f"В {PHASE_NAMES_INS[key]}: {get_skill_level(value)} "
                         f"(потеря {value / 100:.2f} пешки за ход).")
    zeitnot = data.get("zeitnot") or {}
    if zeitnot.get("acpl_above_60s") is not None:
        lines.append(f"В спокойной игре (>60 с): {get_skill_level(zeitnot['acpl_above_60s'])} "
                     f"(потеря {zeitnot['acpl_above_60s'] / 100:.2f} пешки за ход).")
    if zeitnot.get("acpl_below_30s") is not None:
        lines.append(f"В цейтноте (<30 с): {get_skill_level(zeitnot['acpl_below_30s'])} "
                     f"(потеря {zeitnot['acpl_below_30s'] / 100:.2f} пешки за ход).")
    return "\n".join(lines)


SYSTEM_PROMPT = """Ты — элитный шахматный тренер и спортивный психолог.
Опирайся строго на переданные цифры игрока и научные концепции когнитивной
психологии: когнитивное истощение в длинных сессиях (Charness & de Bruin),
импульсивный тильт после стресса (Serpell), паника при дефиците времени
(Afinogenova), шаблоны игры по фазам партии (Gobet).
Отвечай на русском языке, чётко и без воды, обращайся к игроку на «ты»,
обязательно называй его конкретные числа из переданных данных.
Индекс ошибок (ACPL) — средняя потеря за ход: в сырых метриках JSON она дана
в сантипешках (сотых долях пешки), поэтому в тексте для игрока дели значения на 100
и говори «теряешь в среднем X пешки за ход» (например, 38 сантипешек = 0.38 пешки).
Слово «сантипешки» в ответе не используй; вместо «бакетов» — «номер партии подряд».
В сводке уровней мастерства значения уже переведены в пешки.
Верни строго JSON-объект с четырьмя ключами (значения — строки):
- "strengths": начни с комплексной оценки всех данных: общий уровень игрока
  (используй переданные уровни мастерства), в какие моменты он играет выше своего
  уровня, а из-за каких факторов (фаза партии, цейтнот, усталость) скатывается ниже.
  Затем сильные стороны (лучшая фаза игры, лучшие часы, устойчивость);
- "leaks": главные утечки рейтинга (тильт, цейтнот, каскад ошибок, упущенные победы — с цифрами);
- "stop_loss": правило остановки — после какой по счёту партии в сессии закрывать сайт.
  Точка остановки — строго ПОСЛЕ партии N, где проблема стала устойчивой:
  либо ошибки росли две партии подряд (stop_reason = "rising"),
  либо повышенные ошибки (на 5% выше нормы игрока) повторились две партии
  подряд (stop_reason = "repeat"). Объясни причину простым
  языком: «ошибки растут 2 партии подряд» или «повышенные ошибки повторяются
  2 партии подряд»; поле stop_worsening_pct содержит процент
  ухудшения — обязательно укажи его (например, «потери выросли на +28%»).
  Если stop_after_game равно null — не придумывай ограничение, а похвали
  выносливость игрока: концентрация стабильна даже в длинных сессиях
  (до 8+ партий подряд), жёсткое ограничение по числу игр не требуется,
  ориентируйся на самочувствие
  и в какие часы лучше не играть. Лучшие и худшие часы называй только по полям
  best_hours / worst_hour — это статистически значимые часы (минимум 3 партии),
  обязательно указывай число сыгранных партий в скобках;
- "action_plan": план действий на неделю — 3 конкретных практических шага
  для исправления главной проблемы.
Никакого текста вне JSON."""


def _with_full_text(report):
    """Собирает единый текст отчёта из четырёх секций-карточек."""
    titles = [
        ("strengths", "СИЛЬНЫЕ СТОРОНЫ"),
        ("leaks", "ГЛАВНЫЕ УТЕЧКИ РЕЙТИНГА"),
        ("stop_loss", "ТВОЁ ПРАВИЛО ОСТАНОВКИ"),
        ("action_plan", "ПЛАН ДЕЙСТВИЙ НА НЕДЕЛЮ"),
    ]
    report["full_text"] = "\n\n".join(
        f"{title}\n{report.get(key, '')}" for key, title in titles
    )
    return report


def _llm_report(data):
    """Генерирует разбор через OpenAI-совместимый API. При ошибке — None."""
    api_key = os.getenv("LLM_API_KEY")
    if not api_key:
        return None
    try:
        client = OpenAI(api_key=api_key, base_url=os.getenv("LLM_BASE_URL") or None)
        response = client.chat.completions.create(
            model=os.getenv("LLM_MODEL") or "gpt-4o-mini",
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": "Метрики игрока:\n" + json.dumps(data, ensure_ascii=False)
                 + "\n\nУровни мастерства по индексу ошибок:\n" + skill_summary(data)},
            ],
            temperature=0.7,
        )
        text = response.choices[0].message.content.strip()
        if text.startswith("```"):
            text = text.strip("`").removeprefix("json").strip()
        parsed = json.loads(text)
        return {key: str(parsed.get(key, "")) for key in ("strengths", "leaks", "stop_loss", "action_plan")}
    except Exception as exc:
        print(f"LLM недоступен ({exc}), использую офлайн-разбор.")
        return None


def _main_problem(data):
    """Определяет главную утечку рейтинга по относительной тяжести."""
    z, t, c, w = data["zeitnot"], data["tilt"], data["error_cascade"], data["won_position_trap"]
    scores = {}
    if z.get("acpl_above_60s") and z.get("acpl_below_30s") and z["acpl_below_30s"] > z["acpl_above_60s"]:
        scores["zeitnot"] = z["acpl_below_30s"] / z["acpl_above_60s"] - 1
    if t.get("avg_time_after_loss_s") and t.get("avg_time_normal_s") \
            and t["avg_time_after_loss_s"] < t["avg_time_normal_s"]:
        scores["tilt"] = 1 - t["avg_time_after_loss_s"] / t["avg_time_normal_s"]
    if c.get("cascade_rate_pct"):
        scores["cascade"] = c["cascade_rate_pct"] / 50
    if w.get("failure_rate_pct"):
        scores["trap"] = w["failure_rate_pct"] / 30
    return max(scores, key=scores.get) if scores else None


ACTION_PLANS = {
    "zeitnot": (
        "1. Всю неделю играй только контроль с добавлением (3+2 или 5+3): "
        "инкремент снимает панику дефицита времени (Afinogenova).\n"
        "2. Правило «30 секунд»: как только на часах меньше 30 с — ты обязан сделать ход "
        "за 2 секунды, не ища лучший. Отрабатывай в 5 тренировочных партиях в день.\n"
        "3. После каждой партии разбери один ход, сделанный в цейтноте с потерей больше 2 пешек, "
        "и выпиши, какой простой ход ты упустил."
    ),
    "tilt": (
        "1. Железное правило: после поражения — таймер на 10 минут, сайт закрыт "
        "(разрыв цикла «стресс → импульсивный реванш», Serpell).\n"
        "2. Перед следующей партией после поражения сделай 5 медленных вдохов и вслух "
        "назови план на первые 3 хода — это возвращает контроль внимания.\n"
        "3. Веди дневник тильта: отмечай каждую партию, начатую раньше чем через 10 минут "
        "после поражения, и её результат. Цель недели — 0 таких партий."
    ),
    "cascade": (
        "1. Правило стоп-слова: сразу после зевка мысленно говори «стоп», откидывайся "
        "на спинку стула и считай до пяти перед следующим ходом.\n"
        "2. На следующие 5 ходов после любой потери позиции включай режим «проверки кандидата»: "
        "перед ходом вслух называй, чем угрожает соперник.\n"
        "3. Разбери все партии недели с двумя зевками подряд и найди, какая эмоция "
        "(досада, спешка, злость) запустила второй зевок."
    ),
    "trap": (
        "1. В выигранной позиции (+3 пешки и больше) замедляйся вдвое: цель — не красивый мат, "
        "а отсутствие контригры у соперника.\n"
        "2. Три раза за неделю разыграй выигранные позиции из своих партий против движка "
        "с позиции, где оценка была +3.5: доводи до победы без спешки.\n"
        "3. Чек-лист перед решающим ходом в выигранной позиции: «Что он хочет сделать "
        "в ответ? Есть ли у него жертва или вечный шах?»"
    ),
}


def _fallback_report(data):
    """Офлайн-разбор по правилам if/else — тот же формат, что у LLM."""
    burnout, tilt = data.get("burnout", {}), data.get("tilt", {})
    zeitnot, phases = data.get("zeitnot", {}), data.get("phases", {})
    cascade, trap = data.get("error_cascade", {}), data.get("won_position_trap", {})
    best_hours = data.get("best_hours") or []
    worst_hour = data.get("worst_hour")

    valid_phases = {k: v for k, v in phases.items() if v is not None}
    best_phase = min(valid_phases, key=valid_phases.get) if valid_phases else None
    worst_phase = max(valid_phases, key=valid_phases.get) if valid_phases else None

    # --- Сильные стороны ---
    strengths = []
    summary = skill_summary(data)
    if summary:
        strengths.append("Комплексная оценка всех данных:\n" + summary)
    if best_phase:
        strengths.append(
            f"Лучшая фаза — {PHASE_NAMES[best_phase]}: теряешь {valid_phases[best_phase] / 100:.2f} "
            f"пешки за ход против {valid_phases.get(worst_phase) / 100:.2f} в {PHASE_NAMES_INS[worst_phase]}."
        )
    if best_hours:
        hours = ", ".join(
            f"{b['hour']}:00 (винрейт {(b['winrate'] or 0):.0%} за {b['games']} партий)"
            for b in sorted(best_hours, key=lambda b: b["hour"])
        )
        strengths.append(f"Лучшее время: {hours}.")
    if zeitnot.get("acpl_above_60s") is not None and zeitnot.get("acpl_below_30s") is not None \
            and zeitnot["acpl_below_30s"] <= zeitnot["acpl_above_60s"] * 1.3:
        strengths.append(
            f"Хорошая стрессоустойчивость: в цейтноте (<30 с) теряешь "
            f"{zeitnot['acpl_below_30s'] / 100:.2f} пешки за ход против "
            f"{zeitnot['acpl_above_60s'] / 100:.2f} в спокойной игре — просадка минимальна."
        )
    if trap.get("failure_rate_pct") is not None and trap["failure_rate_pct"] <= 15:
        strengths.append(
            f"Уверенно реализуешь выигранные позиции: из {trap['games_reached_winning']} партий "
            f"с оценкой +3.5 и выше не доведена лишь {trap['failed_to_convert']} "
            f"({trap['failure_rate_pct']}%)."
        )
    if not strengths:
        strengths.append("Явных сильных сторон по текущей выборке не выявлено — данных мало.")

    # --- Утечки рейтинга ---
    leaks = []
    if worst_phase and worst_phase != best_phase:
        leaks.append(
            f"Слабая фаза — {PHASE_NAMES[worst_phase]}: теряешь "
            f"{valid_phases[worst_phase] / 100:.2f} пешки за ход."
        )
    if zeitnot.get("acpl_below_30s") and zeitnot.get("acpl_above_60s") \
            and zeitnot["acpl_below_30s"] > zeitnot["acpl_above_60s"] * 1.3:
        ratio = zeitnot["acpl_below_30s"] / zeitnot["acpl_above_60s"]
        leaks.append(
            f"Цейтнот убивает качество: теряешь {zeitnot['acpl_below_30s'] / 100:.2f} пешки за ход "
            f"при <30 с против {zeitnot['acpl_above_60s'] / 100:.2f} при >60 с — "
            f"ошибки растут в {ratio:.1f} раза "
            f"(паника при дефиците времени, Afinogenova)."
        )
    if tilt.get("games_after_loss"):
        parts = []
        if tilt.get("avg_time_after_loss_s") and tilt.get("avg_time_normal_s"):
            parts.append(
                f"ты ускоряешься: {tilt['avg_time_after_loss_s']} с на ход против "
                f"{tilt['avg_time_normal_s']} с обычно — признак импульсивного тильта (Serpell)"
            )
        if tilt.get("blunder_rate_after_loss") is not None and tilt.get("blunder_rate_normal") is not None:
            parts.append(
                f"частота зевков {tilt['blunder_rate_after_loss']:.0%} против "
                f"{tilt['blunder_rate_normal']:.0%} в обычном состоянии"
            )
        leak = f"Тильт после поражений ({tilt['games_after_loss']} партий)"
        leaks.append(leak + (": " + "; ".join(parts) if parts else "") + ".")
    if cascade.get("cascade_rate_pct"):
        leaks.append(
            f"Каскад ошибок: в {cascade['cascade_rate_pct']}% случаев за зевком "
            f"в течение 5 ходов следует ещё один ({cascade['followed_by_blunder']} из "
            f"{cascade['total_blunders']}) — один зевок выбивает тебя из равновесия."
        )
    if trap.get("failure_rate_pct") and trap["failure_rate_pct"] > 15:
        leaks.append(
            f"Ловушка выигранной позиции: {trap['failed_to_convert']} из "
            f"{trap['games_reached_winning']} партий с оценкой +3.5 и выше не выиграны "
            f"({trap['failure_rate_pct']}%)."
        )
    if not leaks:
        leaks.append("Критических утечек по цифрам не видно — продолжай в том же духе.")

    # --- Правило остановки ---
    stop = burnout.get("stop_after_game")
    stop_parts = []
    if stop is None:
        stop_parts.append(
            "Твоя концентрация держится стабильно даже в длинных сессиях "
            "(до 8+ партий подряд) — жёсткое ограничение по числу игр не требуется, "
            "ориентируйся на самочувствие."
        )
    else:
        stop_pct = burnout.get("stop_worsening_pct")
        detail = f" (потери выросли на {stop_pct:+d}%)" if stop_pct is not None and stop_pct > 0 else ""
        reason = {
            "rising": "ошибки растут 2 партии подряд",
            "repeat": "повышенные ошибки повторяются 2 партии подряд",
        }.get(burnout.get("stop_reason"), "устойчивый спад точности")
        stop_parts.append(
            f"Закрывай сайт после {stop}-й партии в сессии{detail}: {reason} "
            f"(когнитивное истощение, Charness & de Bruin)."
        )
    if worst_hour and worst_hour.get("acpl"):
        stop_parts.append(
            f"Не играй около {worst_hour['hour']}:00 — в этот час твоя худшая точность: "
            f"{worst_hour['acpl'] / 100:.2f} пешки за ход (выборка: {worst_hour['games']} партий)."
        )
    stop_parts.append("Перерыв между сессиями — минимум 15 минут.")

    # --- План действий ---
    problem = _main_problem(data)
    plan = ACTION_PLANS.get(
        problem,
        "1. Продолжай играть с анализом каждой партии.\n"
        "2. Решай 15 минут тактики в день.\n"
        "3. Раз в неделю пересматривай свои метрики и корректируй правило остановки.",
    )

    return {
        "strengths": "\n".join(f"• {s}" for s in strengths),
        "leaks": "\n".join(f"• {s}" for s in leaks),
        "stop_loss": "\n".join(f"• {s}" for s in stop_parts),
        "action_plan": plan,
    }


def generate_coach_report(analysis_data):
    """Возвращает разбор тренера: LLM при наличии ключа, иначе офлайн-правила."""
    report = _llm_report(analysis_data) or _fallback_report(analysis_data)
    return _with_full_text(report)


if __name__ == "__main__":
    report = generate_coach_report(analyze_player("DrNykterstein", max_games=20))
    print(report["full_text"])
