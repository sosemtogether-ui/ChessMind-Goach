"""Предзагрузка демо-профилей: полные кэши data/{username}.json по 100 партий."""

import json
import time

from lichess_fetcher import cache_path, load_games

DEMO_PLAYERS = ["user09901", "DrNykterstein", "penguingim1"]
MAX_GAMES = 100


def main():
    for username in DEMO_PLAYERS:
        path = cache_path(username)
        if path.exists():
            with open(path, encoding="utf-8") as f:
                cached = json.load(f)
            if len(cached) < MAX_GAMES:
                print(f"{username}: старый кэш ({len(cached)} партий) меньше {MAX_GAMES}, скачиваю заново")
                path.unlink()
            else:
                print(f"{username}: кэш уже полный ({len(cached)} партий)")

        try:
            games = load_games(username, max_games=MAX_GAMES)
        except Exception as exc:
            print(f"{username}: ОШИБКА загрузки — {exc}")
            continue

        with_evals = sum(1 for g in games if any(e is not None for e in g["evals"]))
        print(f"{username}: скачано {len(games)} партий, с оценками evals: {with_evals}")
        time.sleep(2)  # бережём rate limit Lichess


if __name__ == "__main__":
    main()
