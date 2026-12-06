from datetime import datetime, timezone

SUPPORTED_GAMES = {"WHITECOLD", "ZOMBIECLAUS"}


def parse_event_match(match_id: int, raw: dict):
    """Разбирает любой JSON катки (победы и поражения) для WHITECOLD и ZOMBIECLAUS."""
    game = raw.get("game")
    if game not in SUPPORTED_GAMES:
        return None

    winner = raw.get("winner")
    winning_ids = set(winner["players"]) if (winner and winner.get("players")) else set()
    is_win = 1 if len(winning_ids) > 0 else 0

    players_raw = raw.get("players", [])
    events = raw.get("events", [])

    # 1. Подарки и смерти
    total_gifts = sum(p.get("gifts", 0) for p in players_raw)
    deaths_map = {}
    for ev in events:
        if ev.get("type") == "death":
            pid = ev.get("player")
            deaths_map[pid] = deaths_map.get(pid, 0) + 1

    # 2. Сплиты локаций и подзадачи (goals)
    splits = []
    goals = []
    clean_duration = 0
    level_event_type = "level_complete" if game == "WHITECOLD" else "level_done"

    for ev in events:
        ev_type = ev.get("type")
        if ev_type == level_event_type:
            dur = ev.get("duration", 0)
            clean_duration += dur
            splits.append({
                "level_index": len(splits) + 1,
                "level_name": ev.get("name", "Unknown"),
                "duration": dur,
                "end_time": ev.get("time", 0)
            })
        elif ev_type == "goal_done":
            goals.append({
                "goal_index": len(goals) + 1,
                "goal_name": ev.get("name", "Unknown"),
                "duration": ev.get("duration", 0),
                "end_time": ev.get("time", 0)
            })

    # 3. Звезды (0 при поражении, 1-3 при победе)
    if not is_win:
        stars = 0
    elif game == "WHITECOLD":
        cond_gifts = total_gifts >= 44
        cond_alive = len(winning_ids) == 6
        stars = 1 + int(cond_gifts) + int(cond_alive)
    else:
        cond_gifts = total_gifts >= 27
        cond_alive = len(winning_ids) == 6
        stars = 1 + int(cond_gifts) + int(cond_alive)

    # 4. Игроки
    players_data = []
    all_ids = []
    for p in players_raw:
        pid = p["id"]
        all_ids.append(pid)
        players_data.append({
            "player_id": pid,
            "kills": p.get("kills", 0),
            "gifts": p.get("gifts", 0),
            "deaths": deaths_map.get(pid, 0),
            "is_winner": 1 if pid in winning_ids else 0
        })

    return {
        "match_id": match_id,
        "game": game,
        "is_win": is_win,
        "is_owned": 1 if raw.get("owned") else 0,
        "server": raw.get("server"),
        "played_at": datetime.fromtimestamp(raw.get("end", 0), tz=timezone.utc).isoformat(),
        "total_raw_duration": raw.get("end", 0) - raw.get("start", 0),
        "clean_duration": clean_duration,
        "total_gifts": total_gifts,
        "survivors_count": len(winning_ids),
        "stars": stars,
        "all_ids": all_ids,
        "players": players_data,
        "splits": splits,
        "goals": goals
    }
