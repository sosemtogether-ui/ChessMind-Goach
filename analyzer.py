"""Поведенческие и когнитивные метрики игрока на основе данных lichess_fetcher."""

import json
from datetime import datetime, timedelta, timezone

import pandas as pd

from lichess_fetcher import fetch_user_timezone, load_games

BLUNDER_CP = 200                    # потеря больше порога — зевок
MAX_LOSS_CP = 500                   # потолок потери за ход, чтобы мат не ломал среднее
SESSION_GAP_MS = 15 * 60 * 1000     # перерыв больше — новая сессия
TILT_WINDOW_MS = 10 * 60 * 1000     # партия начата в течение 10 минут после поражения
RELAXED_S = 60                      # больше минуты на часах
ZEITNOT_S = 30                      # меньше 30 секунд — цейтнот
WINNING_CP = 350                    # оценка уже выигранной позиции


def _player_moves(game):
    """Ходы игрока: потеря сантипешек, часы после хода и потраченное время.

    evals инвертируются для чёрных, чтобы + всегда означало перевес игрока.
    В clocks первый элемент — стартовое время, поэтому часы после i-го полухода
    лежат в clocks[i+1]; если длины совпадают, формат без стартового элемента.
    """
    evals = game.get("evals") or []
    if not any(e is not None for e in evals):
        return [], []

    sign = 1 if game.get("color") == "white" else -1
    evals = [e * sign if e is not None else None for e in evals]
    parity = 0 if game.get("color") == "white" else 1

    clocks = [c / 100 for c in game.get("clocks") or []]
    if len(clocks) == len(evals) + 1:
        aligned = clocks
    elif len(clocks) == len(evals):
        aligned = [None] + clocks
    else:
        aligned = None

    moves = []
    for i in range(len(evals)):
        if i % 2 != parity:
            continue
        after, before = evals[i], evals[i - 1] if i > 0 else 0
        loss = None
        if after is not None and before is not None:
            loss = max(0, min(MAX_LOSS_CP, before - after))

        clock_after = time_spent = None
        if aligned and i + 1 < len(aligned) and aligned[i] is not None and aligned[i + 1] is not None:
            clock_after = aligned[i + 1]
            time_spent = max(0.0, aligned[i] - aligned[i + 1])

        moves.append({
            "move_no": len(moves) + 1,
            "loss": loss,
            "blunder": loss is not None and loss > BLUNDER_CP,
            "clock_after": clock_after,
            "time_spent": time_spent,
        })
    return moves, evals


def _build_frames(games, tz_offset_hours=0):
    """Строит таблицы партий и ходов с сессиями и флагом «после поражения»."""
    player_tz = timezone(timedelta(hours=tz_offset_hours))
    game_rows, move_rows = [], []
    for g in games:
        moves, evals = _player_moves(g)
        if not moves:
            continue
        losses = [m["loss"] for m in moves if m["loss"] is not None]
        game_rows.append({
            "id": g["id"],
            "createdAt": g["createdAt"],
            "hour": datetime.fromtimestamp(g["createdAt"] / 1000, tz=player_tz).hour,
            "result": g["result"],
            "win": g["result"] == "win",
            "acpl": sum(losses) / len(losses) if losses else None,
            "max_eval": max((e for e in evals if e is not None), default=None),
            "blunders": [m["move_no"] for m in moves if m["blunder"]],
        })
        for m in moves:
            move_rows.append({"game_id": g["id"], **m})

    games_df = pd.DataFrame(game_rows).sort_values("createdAt").reset_index(drop=True)
    gap = games_df["createdAt"].diff()
    games_df["session_id"] = (gap > SESSION_GAP_MS).cumsum()
    games_df["session_game_no"] = games_df.groupby("session_id").cumcount() + 1
    games_df["bucket"] = games_df["session_game_no"].clip(upper=8)
    games_df["after_loss"] = (games_df["result"].shift() == "loss") & (gap <= TILT_WINDOW_MS)

    moves_df = pd.DataFrame(move_rows)
    if not moves_df.empty:
        meta = games_df.set_index("id")[["hour", "after_loss"]]
        moves_df = moves_df.join(meta, on="game_id")
    return games_df, moves_df


def _f(value, digits=2):
    """Приводит значение к JSON-совместимому float или None."""
    if value is None or pd.isna(value):
        return None
    return round(float(value), digits)


def _burnout(games_df):
    """1. Точка остановки в сессии: ACPL и винрейт по номеру партии в сессии."""
    overall_acpl = games_df["acpl"].mean()
    overall_winrate = games_df["win"].mean()
    by_bucket = [
        {
            "game_in_session": int(bucket),
            "games": int(len(grp)),
            "acpl": _f(grp["acpl"].mean()),
            "winrate": _f(grp["win"].mean()),
        }
        for bucket, grp in games_df.groupby("bucket")
    ]
    stop_after, stop_pct, stop_reason = None, None, None
    acpls = [b.get("acpl") for b in by_bucket]
    for i in range(1, len(by_bucket)):
        curr, prev = acpls[i], acpls[i - 1]
        if curr is None or prev is None:
            continue
        # а) Ошибки растут две партии подряд (N >= 3).
        rising = i >= 2 and acpls[i - 2] is not None and curr > prev > acpls[i - 2]
        # б) Две партии подряд заметно хуже нормы (+5% к среднему ACPL).
        repeating = bool(overall_acpl) and curr >= overall_acpl * 1.05 and prev >= overall_acpl * 1.05
        if rising or repeating:
            stop_after = by_bucket[i]["game_in_session"]
            stop_reason = "rising" if rising else "repeat"
            if prev:
                stop_pct = round((curr / prev - 1) * 100)
            break
    # Если устойчивого спада нет вплоть до 8+ партии — stop_after_game = None.
    return {
        "overall_acpl": _f(overall_acpl),
        "overall_winrate": _f(overall_winrate),
        "by_game_in_session": by_bucket,
        "stop_after_game": stop_after,
        "stop_worsening_pct": stop_pct,
        "stop_reason": stop_reason,
    }


def _tilt(games_df, moves_df):
    """2. Импульсивный тильт: темп и зевки в партиях сразу после поражения."""
    tilt_games = games_df[games_df["after_loss"]]
    tilt_moves = moves_df[moves_df["after_loss"] == True]
    normal_moves = moves_df[moves_df["after_loss"] == False]
    return {
        "games_after_loss": int(len(tilt_games)),
        "avg_time_after_loss_s": _f(tilt_moves["time_spent"].mean()),
        "avg_time_normal_s": _f(normal_moves["time_spent"].mean()),
        "blunder_rate_after_loss": _f(tilt_moves["blunder"].mean()),
        "blunder_rate_normal": _f(normal_moves["blunder"].mean()),
    }


def _zeitnot(moves_df):
    """3. Стрессоустойчивость: ACPL при > 60 с и при < 30 с на часах."""
    clocked = moves_df.dropna(subset=["clock_after"])
    relaxed = clocked[clocked["clock_after"] > RELAXED_S]["loss"]
    zeitnot = clocked[clocked["clock_after"] < ZEITNOT_S]["loss"]
    return {
        "acpl_above_60s": _f(relaxed.mean()),
        "acpl_below_30s": _f(zeitnot.mean()),
        "moves_above_60s": int(relaxed.notna().sum()),
        "moves_below_30s": int(zeitnot.notna().sum()),
    }


def _phases_and_biorhythms(games_df, moves_df):
    """4. ACPL по фазам игры; винрейт и ACPL по часам суток."""
    def phase(move_no):
        if move_no <= 12:
            return "opening"
        if move_no <= 30:
            return "middlegame"
        return "endgame"

    phases = {
        name: _f(moves_df[moves_df["move_no"].map(phase) == name]["loss"].mean())
        for name in ("opening", "middlegame", "endgame")
    }
    acpl_by_hour = moves_df.groupby("hour")["loss"].mean()
    biorhythms = [
        {
            "hour": int(hour),
            "games": int(len(grp)),
            "winrate": _f(grp["win"].mean()),
            "acpl": _f(acpl_by_hour.get(hour)),
        }
        for hour, grp in games_df.groupby("hour")
    ]

    # Выводы по часам — только при достаточной выборке: >= 3 партий,
    # если таких часов нет вовсе — снижаем порог до >= 2.
    threshold = 3 if any(b["games"] >= 3 for b in biorhythms) else 2
    significant = [b for b in biorhythms if b["games"] >= threshold]
    best_hours, worst_hour = [], None
    if significant:
        top_winrate = max(b["winrate"] or 0 for b in significant)
        best_hours = [b for b in significant if (b["winrate"] or 0) == top_winrate]
        worst_hour = max(significant, key=lambda b: b["acpl"] or 0)

    return {
        "phases": phases,
        "biorhythms": biorhythms,
        "best_hours": best_hours,
        "worst_hour": worst_hour,
    }


def _error_cascade(games_df):
    """5. Каскад ошибок: доля зевков, за которыми в 5 своих ходах следует ещё один."""
    total = followed = 0
    for blunders in games_df["blunders"]:
        for i, move_no in enumerate(blunders):
            total += 1
            if any(move_no < other <= move_no + 5 for other in blunders[i + 1:]):
                followed += 1
    return {
        "total_blunders": total,
        "followed_by_blunder": followed,
        "cascade_rate_pct": _f(followed / total * 100 if total else None),
    }


def _won_position_trap(games_df):
    """6. Ловушка выигранной позиции: достигли +350, но не выиграли."""
    reached = games_df[games_df["max_eval"] >= WINNING_CP]
    failed = reached[reached["result"] != "win"]
    return {
        "games_reached_winning": int(len(reached)),
        "failed_to_convert": int(len(failed)),
        "failure_rate_pct": _f(len(failed) / len(reached) * 100 if len(reached) else None),
    }


def analyze_player(username, max_games=100):
    """Считает все метрики игрока и возвращает JSON-совместимый словарь."""
    games = load_games(username, max_games)[:max_games]
    player_tz = fetch_user_timezone(username)
    games_df, moves_df = _build_frames(games, player_tz["tz_offset_hours"])

    report = {
        "username": username,
        "games_total": len(games),
        "games_analyzed": int(len(games_df)),
        "timezone": player_tz,
    }
    if games_df.empty:
        report["error"] = "Нет партий с оценками движка"
        return report

    report.update({
        "burnout": _burnout(games_df),
        "tilt": _tilt(games_df, moves_df),
        "zeitnot": _zeitnot(moves_df),
        **_phases_and_biorhythms(games_df, moves_df),
        "error_cascade": _error_cascade(games_df),
        "won_position_trap": _won_position_trap(games_df),
    })
    return report


if __name__ == "__main__":
    report = analyze_player("DrNykterstein", max_games=20)
    print(json.dumps(report, ensure_ascii=False, indent=2))
