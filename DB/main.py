import os
import asyncio
import aiohttp
import aiosqlite
import logging
from datetime import datetime, timezone
from dotenv import load_dotenv

from database import DB_FILE, init_db, match_exists, insert_match_data
from parser import parse_event_match, SUPPORTED_GAMES

load_dotenv()

# ================= НАСТРОЙКИ =================
API_TOKEN = os.getenv("API_TOKEN")
MY_PLAYER_ID = int(os.getenv("MY_PLAYER_ID", 0))
BASE_URL = "https://api.vimeworld.com"

if not API_TOKEN:
    raise ValueError("Не найден API_TOKEN! Создай файл .env и добавь туда токен.")
# =============================================


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S"
)


class VimeAPI:
    def __init__(self, token: str):
        self.headers = {"Access-Token": token}
        self.session = None

    async def start(self):
        self.session = aiohttp.ClientSession(headers=self.headers)

    async def close(self):
        if self.session:
            await self.session.close()

    async def get(self, endpoint: str, params: dict = None):
        url = f"{BASE_URL}{endpoint}"
        while True:
            try:
                async with self.session.get(url, params=params, timeout=10) as resp:
                    rem = int(resp.headers.get("X-RateLimit-Remaining", 50))
                    reset = int(resp.headers.get("X-RateLimit-Reset-After", 5))

                    if resp.status == 429 or rem < 5:
                        logging.warning(f"Лимит API ({rem}). Пауза {reset + 1} сек...")
                        await asyncio.sleep(reset + 1)
                        if resp.status == 429:
                            continue

                    if resp.status != 200:
                        await asyncio.sleep(3)
                        return None

                    data = await resp.json()
                    if isinstance(data, dict) and "error" in data:
                        if data["error"].get("error_code") == 2:
                            await asyncio.sleep(reset + 1)
                            continue
                        logging.error(f"Ошибка API: {data['error']}")
                        return None
                    return data
            except Exception as e:
                logging.error(f"Ошибка сети: {e}")
                await asyncio.sleep(5)


async def cache_players(api: VimeAPI, db: aiosqlite.Connection, player_ids: list):
    missing = []
    for pid in player_ids:
        async with db.execute("SELECT 1 FROM players_cache WHERE player_id = ?", (pid,)) as cur:
            if not await cur.fetchone():
                missing.append(str(pid))

    if not missing:
        return

    users = await api.get(f"/user/{','.join(missing)}")
    if users:
        now = datetime.now(timezone.utc).isoformat()
        for u in users:
            await db.execute(
                "INSERT OR REPLACE INTO players_cache VALUES (?, ?, ?, ?)",
                (u["id"], u["username"], u.get("rank", "PLAYER"), now)
            )
        await db.commit()


async def process_match(api: VimeAPI, db: aiosqlite.Connection, match_id: str):
    match_id = str(match_id)
    if await match_exists(db, match_id):
        return False

    raw = await api.get(f"/match/{match_id}")
    if not raw:
        return False

    parsed = parse_event_match(match_id, raw)
    if not parsed:
        return False

    await insert_match_data(db, parsed)
    await cache_players(api, db, parsed["all_ids"])

    m, s = divmod(parsed["clean_duration"], 60)
    status = f"ПОБЕДА ({parsed['stars']}★)" if parsed["is_win"] else f"ПОРАЖЕНИЕ (этапов: {len(parsed['splits'])})"
    logging.info(
        f"[+] [{parsed['game']}] Матч #{match_id} | {status} | "
        f"Время: {m}:{s:02d} ({parsed['clean_duration']}с) | Подарков: {parsed['total_gifts']}"
    )
    return True




async def sync_history(api: VimeAPI, db: aiosqlite.Connection):
    logging.info(f"Проверяем последние 50 матчей игрока {MY_PLAYER_ID}...")
    data = await api.get(f"/user/{MY_PLAYER_ID}/matches", params={"count": 50})
    if not data or "matches" not in data:
        return

    added = 0
    for m in reversed(data["matches"]):
        if m.get("game") in SUPPORTED_GAMES and m.get("win") is True:
            if await process_match(api, db, int(m["id"])):
                added += 1
    logging.info(f"История проверена. Новых побед добавлено: {added}")


async def main():
    api = VimeAPI(API_TOKEN)
    await api.start()

    try:
        async with aiosqlite.connect(DB_FILE) as db:
            await init_db(db)
            await sync_history(api, db)
            
            async with db.execute("SELECT value FROM parser_state WHERE key = 'last_id'") as cur:
                row = await cur.fetchone()
                last_id = int(row[0]) if row else None

            if not last_id:
                latest = await api.get("/match/latest", params={"count": 1})
                if latest:
                    last_id = int(latest[0]["id"])
                    await db.execute("INSERT INTO parser_state VALUES ('last_id', ?)", (str(last_id),))
                    await db.commit()

            logging.info(f"Мониторинг сервера запущен (курсор: {last_id})...")

            while True:
                matches = await api.get("/match/list", params={"count": 100, "after": str(last_id)})
                if not matches:
                    await asyncio.sleep(60)
                    continue

                max_id = last_id
                for m in matches:
                    mid_str = str(m["id"])
                    mid_int = int(mid_str)
                    if mid_int > max_id:
                        max_id = mid_int
                    if m.get("game") in SUPPORTED_GAMES:
                        await process_match(api, db, mid_str)

                if max_id > last_id:
                    last_id = max_id
                    await db.execute("UPDATE parser_state SET value = ? WHERE key = 'last_id'", (str(last_id),))
                    await db.commit()



                if len(matches) < 100:
                    await asyncio.sleep(60)
    finally:
        await api.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logging.info("Остановлено пользователем.")
