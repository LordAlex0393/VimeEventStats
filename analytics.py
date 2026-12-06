import json
import math
import aiosqlite
from collections import defaultdict

MY_PLAYER_ID = 1486853
CURRENT_YEAR = "2026"


async def get_filter_options(db_path: str):
    """Возвращает списки игр, серверов и игроков для фильтров."""
    async with aiosqlite.connect(db_path) as db:
        db.row_factory = aiosqlite.Row

        games = [r["game"] async for r in await db.execute(
            "SELECT DISTINCT game FROM matches WHERE game IS NOT NULL ORDER BY game"
        )]

        servers = [r["server"] async for r in await db.execute(
            "SELECT DISTINCT server FROM matches WHERE server IS NOT NULL ORDER BY server"
        )]

        async with db.execute("""
            SELECT p.player_id, COALESCE(c.username, 'ID:' || p.player_id) as username,
                   COALESCE(c.rank, 'PLAYER') as rank, COUNT(*) as games
            FROM match_players p
            LEFT JOIN players_cache c ON p.player_id = c.player_id
            GROUP BY p.player_id
            ORDER BY games DESC
        """) as cur:
            players = [dict(r) async for r in cur]

    return {"games": games, "servers": servers, "players": players}


async def build_full_analytics(
    db_path: str,
    game: str = "all",
    owned: str = "all",
    scope: str = "my",
    stars: int = 0,
    server: str = "all",
    player_id: int = 0,
    win_only: bool = True,
    date_from: str = "",
    date_to: str = "",
    min_survivors: int = 0
):
    async with aiosqlite.connect(db_path) as db:
        db.row_factory = aiosqlite.Row

        players_map = {}
        async with db.execute("SELECT player_id, username, rank FROM players_cache") as cur:
            async for r in cur:
                players_map[r["player_id"]] = {"username": r["username"], "rank": r["rank"]}

        async with db.execute("SELECT * FROM matches ORDER BY played_at ASC") as cur:
            all_matches = [dict(r) async for r in cur]

        filtered = []
        for m in all_matches:
            is_priv = int(m.get("is_owned") or 0)
            if owned == "private" and is_priv != 1:
                continue
            if owned == "public" and is_priv != 0:
                continue
            if game != "all" and m.get("game") != game:
                continue
            if win_only and m["is_win"] != 1:
                continue
            if stars > 0 and m["stars"] != stars:
                continue
            if server != "all" and m["server"] != server:
                continue
            if min_survivors > 0 and m["survivors_count"] < min_survivors:
                continue
            if date_from and m["played_at"][:10] < date_from:
                continue
            if date_to and m["played_at"][:10] > date_to:
                continue

            pids = json.loads(m["player_ids_json"] or "[]")
            is_mine = MY_PLAYER_ID in pids
            if scope == "my" and not is_mine:
                continue
            if scope == "global" and is_mine:
                continue
            if player_id > 0 and player_id not in pids:
                continue

            m["player_ids"] = pids
            m["is_owned"] = is_priv
            filtered.append(m)

        if not filtered:
            return {"empty": True}

        match_ids = [m["match_id"] for m in filtered]
        ph = ",".join("?" * len(match_ids))

        splits_map = defaultdict(list)
        async with db.execute(f"SELECT * FROM match_splits WHERE match_id IN ({ph}) ORDER BY level_index", match_ids) as cur:
            async for r in cur:
                splits_map[r["match_id"]].append(dict(r))

        goals_map = defaultdict(list)
        async with db.execute(f"SELECT * FROM match_goals WHERE match_id IN ({ph}) ORDER BY goal_index", match_ids) as cur:
            async for r in cur:
                goals_map[r["match_id"]].append(dict(r))

        m_players_map = defaultdict(list)
        async with db.execute(f"SELECT * FROM match_players WHERE match_id IN ({ph})", match_ids) as cur:
            async for r in cur:
                p = dict(r)
                info = players_map.get(p["player_id"], {"username": f"ID:{p['player_id']}", "rank": "PLAYER"})
                p.update(info)
                m_players_map[r["match_id"]].append(p)

        return _calculate_metrics(filtered, splits_map, goals_map, m_players_map, players_map)

def _calculate_metrics(filtered, splits_map, goals_map, m_players_map, players_map):
    durations = [m["clean_duration"] for m in filtered]
    year_durs = [m["clean_duration"] for m in filtered if m["played_at"].startswith(CURRENT_YEAR)]
    
    pb_all = min(durations)
    pb_year = min(year_durs) if year_durs else None
    avg_time = round(sum(durations) / len(durations), 1)
    median_time = sorted(durations)[len(durations) // 2]
    std_dev = round(math.sqrt(sum((x - avg_time) ** 2 for x in durations) / len(durations)), 1)
    avg_lobby = round(sum(m["total_raw_duration"] - m["clean_duration"] for m in filtered) / len(filtered), 1)

    # Локации (Splits)
    loc_data = defaultdict(lambda: {"name": "", "all": [], "year": []})
    for m in filtered:
        is_yr = m["played_at"].startswith(CURRENT_YEAR)
        for s in splits_map[m["match_id"]]:
            idx = s["level_index"]
            loc_data[idx]["name"] = s["level_name"]
            loc_data[idx]["all"].append(s["duration"])
            if is_yr:
                loc_data[idx]["year"].append(s["duration"])

    locations = []
    sob_all, sob_year = 0, 0
    for idx in sorted(loc_data.keys()):
        d = loc_data[idx]
        b_all = min(d["all"])
        b_yr = min(d["year"]) if d["year"] else None
        avg_l = round(sum(d["all"]) / len(d["all"]), 1)
        sob_all += b_all
        if b_yr is not None:
            sob_year += b_yr
        locations.append({
            "index": idx, "name": d["name"], "count": len(d["all"]),
            "best_all": b_all, "best_year": b_yr, "avg": avg_l,
            "worst": max(d["all"]), "time_loss": round(avg_l - b_all, 1)
        })

    # Цели / Задания (Goals)
    goal_data = defaultdict(list)
    for m in filtered:
        for g in goals_map[m["match_id"]]:
            goal_data[g["goal_name"]].append(g["duration"])

    goals_summary = []
    for g_name, times in goal_data.items():
        avg_g = round(sum(times) / len(times), 1)
        goals_summary.append({
            "name": g_name, "count": len(times),
            "best": min(times), "avg": avg_g, "worst": max(times),
            "total_time": sum(times)
        })
    goals_summary.sort(key=lambda x: x["avg"], reverse=True)

    # Игроки и составы пати (Squads)
    p_agg = {}
    squads = defaultdict(lambda: {"times": [], "stars3": 0, "names": []})
    servers_agg = defaultdict(lambda: {"times": [], "lobby": []})

    for m in filtered:
        mid = m["match_id"]
        servers_agg[m["server"]]["times"].append(m["clean_duration"])
        servers_agg[m["server"]]["lobby"].append(m["total_raw_duration"] - m["clean_duration"])

        pids_sorted = tuple(sorted(m["player_ids"]))
        squads[pids_sorted]["times"].append(m["clean_duration"])
        if m["stars"] == 3:
            squads[pids_sorted]["stars3"] += 1
        if not squads[pids_sorted]["names"]:
            squads[pids_sorted]["names"] = [
                players_map.get(pid, {"username": f"ID:{pid}"})["username"] for pid in pids_sorted
            ]

        for p in m_players_map[mid]:
            pid = p["player_id"]
            if pid not in p_agg:
                p_agg[pid] = {
                    "player_id": pid, "username": p["username"], "rank": p["rank"],
                    "games": 0, "wins_alive": 0, "kills": 0, "gifts": 0, "deaths": 0, "best_run": 999999
                }
            st = p_agg[pid]
            st["games"] += 1
            st["wins_alive"] += p["is_winner"]
            st["kills"] += p["kills"]
            st["gifts"] += p["gifts"]
            st["deaths"] += p["deaths"]
            if m["clean_duration"] < st["best_run"]:
                st["best_run"] = m["clean_duration"]

    players_list = sorted(p_agg.values(), key=lambda x: x["games"], reverse=True)
    for p in players_list:
        g = p["games"]
        p["avg_kills"] = round(p["kills"] / g, 1)
        p["avg_gifts"] = round(p["gifts"] / g, 1)
        p["survival_rate"] = round((p["wins_alive"] / g) * 100, 1)

    squads_list = [{
        "players": ", ".join(v["names"]),
        "games": len(v["times"]),
        "pb": min(v["times"]),
        "avg": round(sum(v["times"]) / len(v["times"]), 1),
        "stars3_rate": round(v["stars3"] / len(v["times"]) * 100, 1)
    } for v in squads.values()]
    squads_list.sort(key=lambda x: (x["games"], -x["pb"]), reverse=True)

    servers_list = [{
        "server": srv,
        "games": len(v["times"]),
        "pb": min(v["times"]),
        "avg": round(sum(v["times"]) / len(v["times"]), 1),
        "avg_lobby": round(sum(v["lobby"]) / len(v["lobby"]), 1)
    } for srv, v in servers_agg.items()]
    servers_list.sort(key=lambda x: x["avg"])

    history = [{
        "match_id": str(m["match_id"]), "game": m.get("game", ""), "server": m["server"],
        "played_at": m["played_at"], "clean_duration": m["clean_duration"],
        "lobby_wait": m["total_raw_duration"] - m["clean_duration"],
        "gifts": m["total_gifts"], "survivors": m["survivors_count"], "stars": m["stars"],
        "is_win": m["is_win"], "is_owned": m["is_owned"],
        "splits": splits_map[m["match_id"]], "goals": goals_map[m["match_id"]],
        "players": m_players_map[m["match_id"]]
    } for m in filtered]

    return {
        "empty": False,
        "year": CURRENT_YEAR,
        "kpi": {
            "total_runs": len(filtered), "pb_all": pb_all, "pb_year": pb_year,
            "sob_all": sob_all, "sob_year": sob_year or None,
            "potential_save": pb_all - sob_all, "avg_time": avg_time,
            "median_time": median_time, "std_dev": std_dev, "avg_lobby": avg_lobby,
            "three_star_rate": round(sum(1 for m in filtered if m["stars"] == 3) / len(filtered) * 100, 1),
            "avg_gifts": round(sum(m["total_gifts"] for m in filtered) / len(filtered), 1),
            "avg_survivors": round(sum(m["survivors_count"] for m in filtered) / len(filtered), 1)
        },
        "locations": locations,
        "goals": goals_summary,
        "players": players_list,
        "squads": squads_list[:20],
        "servers": servers_list,
        "matches": history
    }
