"""Загрузка партий с Lichess, кэширование в JSON и дооценка через локальный Stockfish."""

import json
import os
import shutil
from pathlib import Path

import requests

API_URL = "https://lichess.org/api/games/user/{username}"
DATA_DIR = Path(__file__).parent / "data"
STOCKFISH_DIR = Path(__file__).parent / "stockfish"
STOCKFISH_DEPTH = 8  # быстрая глубина: десятки партий оцениваются за секунды

# Lichess отдаёт 404 на запросы со стандартным User-Agent (python-requests/curl),
# поэтому отправляем осмысленный заголовок.
HEADERS = {
    "Accept": "application/x-ndjson",
    "User-Agent": "chess-project-analysis/0.1 (lichess games export)",
}

# Условная оценка в сантипешках для позиций с матом (мат в N ходов).
MATE_SCORE = 10000

# Смещение часового пояса по коду страны (профиль Lichess не хранит сам пояс).
COUNTRY_TZ = {
    "KZ": 5, "RU": 3, "BY": 3, "UA": 2, "GB": 0, "DE": 1, "FR": 1, "US": -5,
    "IN": 5.5, "ES": 1, "IT": 1, "PL": 1, "NL": 1, "SE": 1, "NO": 1, "FI": 2,
    "EE": 2, "LV": 2, "LT": 2, "TR": 3, "GE": 4, "AZ": 4, "AM": 4, "UZ": 5,
    "CN": 8, "JP": 9, "BR": -3, "AR": -3, "CA": -5, "MX": -6, "AU": 10,
}


def fetch_user_timezone(username):
    """Часовой пояс игрока по profile.country из API Lichess.

    Возвращает {"tz_offset_hours": смещение, "tz_label": метка}.
    Если страна не указана или запрос недоступен — UTC (0).
    """
    try:
        response = requests.get(
            f"https://lichess.org/api/user/{username}",
            headers={"User-Agent": HEADERS["User-Agent"]},
            timeout=15,
        )
        response.raise_for_status()
        country = (response.json().get("profile") or {}).get("country")
    except Exception:
        country = None
    if not country:
        return {"tz_offset_hours": 0, "tz_label": "UTC+0 (страна не указана в профиле)"}
    offset = COUNTRY_TZ.get(country.upper(), 0)
    return {"tz_offset_hours": offset, "tz_label": f"UTC{offset:+g} ({country.upper()})"}


def cache_path(username):
    """Путь к кэшу игрока: data/{username.lower().strip()}.json."""
    return DATA_DIR / f"{username.lower().strip()}.json"


def _player_color(game, username):
    """Определяет, каким цветом играл пользователь."""
    for color in ("white", "black"):
        user = game.get("players", {}).get(color, {}).get("user", {})
        if user.get("name", "").lower() == username.lower():
            return color
    return None


def _result_for(game, color):
    """Результат партии с точки зрения игрока: win / loss / draw."""
    winner = game.get("winner")
    if winner is None or color is None:
        return "draw"
    return "win" if winner == color else "loss"


def _extract_evals(analysis):
    """Извлекает оценки движка (в сантипешках) из поля analysis.

    eval -> значение как есть; mate -> +/-MATE_SCORE; нет данных -> None.
    """
    evals = []
    for move in analysis or []:
        if "eval" in move:
            evals.append(move["eval"])
        elif "mate" in move:
            evals.append(MATE_SCORE if move["mate"] > 0 else -MATE_SCORE)
        else:
            evals.append(None)
    return evals


def parse_game(game, username):
    """Вытаскивает из сырой записи партии нужные поля."""
    color = _player_color(game, username)
    return {
        "id": game.get("id"),
        "createdAt": game.get("createdAt"),
        "speed": game.get("speed"),
        "color": color,
        "result": _result_for(game, color),
        "opening": (game.get("opening") or {}).get("name"),
        "evals": _extract_evals(game.get("analysis")),
        "clocks": game.get("clocks") or [],
        "moves": game.get("moves") or "",
    }


def fetch_games(username, max_games=100):
    """Скачивает партии игрока с Lichess в формате NDJSON."""
    response = requests.get(
        API_URL.format(username=username),
        params={
            "max": max_games,
            "evals": "true",
            "clocks": "true",
            "opening": "true",
            "moves": "true",
            "perfType": "blitz,rapid,bullet",
        },
        headers=HEADERS,
        stream=True,
        timeout=60,
    )
    response.raise_for_status()
    return [parse_game(json.loads(line), username) for line in response.iter_lines() if line]


def _has_evals(game):
    return any(e is not None for e in game.get("evals") or [])


def find_stockfish():
    """Ищет бинарник Stockfish: env STOCKFISH_PATH, папка stockfish/, PATH."""
    candidates = [os.getenv("STOCKFISH_PATH"), shutil.which("stockfish")]
    if STOCKFISH_DIR.exists():
        candidates += [str(p) for p in STOCKFISH_DIR.rglob("stockfish*.exe")]
        candidates += [str(p) for p in STOCKFISH_DIR.rglob("stockfish") if p.is_file()]
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return candidate
    return None


def fill_evals_with_stockfish(games, depth=STOCKFISH_DEPTH):
    """Прогоняет партии без оценок через локальный Stockfish.

    Оценки — с точки зрения белых, в сантипешках (мат = +/-MATE_SCORE),
    один элемент на каждый полуход, как в поле analysis Lichess.
    Возвращает число партий, для которых оценки были добавлены.
    """
    todo = [g for g in games if not _has_evals(g) and g.get("moves")]
    if not todo:
        return 0

    binary = find_stockfish()
    if not binary:
        print(f"Stockfish не найден: {len(todo)} партий остались без оценок. "
              "Положите бинарник в папку stockfish/ или задайте STOCKFISH_PATH.")
        return 0

    import chess
    import chess.engine

    filled = 0
    engine = chess.engine.SimpleEngine.popen_uci(binary)
    try:
        for game in todo:
            board = chess.Board()
            sans = game["moves"].split()
            evals = []
            for san in sans:
                try:
                    board.push_san(san)
                except ValueError:
                    break
                info = engine.analyse(board, chess.engine.Limit(depth=depth))
                evals.append(info["score"].white().score(mate_score=MATE_SCORE))
            if len(evals) == len(sans):
                game["evals"] = evals
                filled += 1
    finally:
        engine.quit()
    print(f"Stockfish: оценено {filled} из {len(todo)} партий без анализа Lichess (depth={depth}).")
    return filled


def _save_cache(username, games):
    DATA_DIR.mkdir(exist_ok=True)
    with open(cache_path(username), "w", encoding="utf-8") as f:
        json.dump(games, f, ensure_ascii=False, indent=2)


def load_games(username, max_games=100):
    """Возвращает до max_games партий игрока, все — с оценками evals.

    Кэш достаточного размера -> срез cached[:max_games] (при необходимости
    дооценка через Stockfish). Пустой/короткий/устаревший кэш -> скачивание
    заново, дооценка и перезапись data/{username.lower().strip()}.json.
    """
    path = cache_path(username)
    cached = []
    if path.exists():
        try:
            with open(path, encoding="utf-8") as f:
                cached = json.load(f) or []
        except (json.JSONDecodeError, OSError):
            cached = []

    if len(cached) >= max_games:
        selected = cached[:max_games]
        # Старый кэш без поля moves нельзя дооценить локально — скачиваем заново.
        # Партии с moves == "" (0 ходов) оценить невозможно, но кэш они не портят.
        stale = any(not _has_evals(g) and g.get("moves") is None for g in selected)
        if not stale:
            if fill_evals_with_stockfish(selected):
                _save_cache(username, cached)
            return selected

    games = fetch_games(username, max_games)
    fill_evals_with_stockfish(games)
    _save_cache(username, games)
    return games


if __name__ == "__main__":
    games = load_games("DrNykterstein", max_games=20)
    with_evals = sum(1 for g in games if any(e is not None for e in g["evals"]))
    print(f"Скачано партий: {len(games)}")
    print(f"Партий с оценками движка: {with_evals}")
