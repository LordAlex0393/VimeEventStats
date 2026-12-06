import aiosqlite
import json

DB_FILE = "whitecold.db"


async def init_db(db: aiosqlite.Connection):
    await db.executescript("""
        CREATE TABLE IF NOT EXISTS matches (
            match_id TEXT PRIMARY KEY,
            game TEXT DEFAULT 'WHITECOLD',
            is_win INTEGER DEFAULT 1,
            is_owned INTEGER DEFAULT 0,
            server TEXT,
            played_at TEXT,
            total_raw_duration INTEGER,
            clean_duration INTEGER,
            total_gifts INTEGER,
            survivors_count INTEGER,
            stars INTEGER,
            player_ids_json TEXT
        );


        CREATE TABLE IF NOT EXISTS match_players (
            match_id TEXT,
            player_id INTEGER,
            kills INTEGER,
            gifts INTEGER,
            deaths INTEGER,
            is_winner INTEGER,
            PRIMARY KEY (match_id, player_id),
            FOREIGN KEY (match_id) REFERENCES matches(match_id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS match_splits (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            match_id TEXT,
            level_index INTEGER,
            level_name TEXT,
            duration INTEGER,
            end_time INTEGER,
            FOREIGN KEY (match_id) REFERENCES matches(match_id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS match_goals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            match_id TEXT,
            goal_index INTEGER,
            goal_name TEXT,
            duration INTEGER,
            end_time INTEGER,
            FOREIGN KEY (match_id) REFERENCES matches(match_id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS players_cache (
            player_id INTEGER PRIMARY KEY,
            username TEXT,
            rank TEXT,
            updated_at TEXT
        );

        CREATE TABLE IF NOT EXISTS parser_state (
            key TEXT PRIMARY KEY,
            value TEXT
        );
    """)

    # --- Автоматическая миграция старой базы ---
    async with db.execute("PRAGMA table_info(matches)") as cur:
        cols_info = await cur.fetchall()
        columns = [row[1] for row in cols_info]
        id_type = next((row[2] for row in cols_info if row[1] == "match_id"), "TEXT")

        if "game" not in columns:
            await db.execute("ALTER TABLE matches ADD COLUMN game TEXT DEFAULT 'WHITECOLD'")
            await db.execute("UPDATE matches SET game = 'WHITECOLD' WHERE game IS NULL")
        if "is_win" not in columns:
            await db.execute("ALTER TABLE matches ADD COLUMN is_win INTEGER DEFAULT 1")
            await db.execute("UPDATE matches SET is_win = 1 WHERE is_win IS NULL")
        if "is_owned" not in columns:
            await db.execute("ALTER TABLE matches ADD COLUMN is_owned INTEGER DEFAULT 0")
            await db.execute("UPDATE matches SET is_owned = 0 WHERE is_owned IS NULL")


        # Если match_id был INTEGER, конвертируем таблицы на TEXT
        if id_type.upper() == "INTEGER":
            await db.executescript("""
                PRAGMA foreign_keys = OFF;
                ALTER TABLE matches RENAME TO matches_old;
                CREATE TABLE matches (
                    match_id TEXT PRIMARY KEY,
                    game TEXT DEFAULT 'WHITECOLD',
                    is_win INTEGER DEFAULT 1,
                    server TEXT,
                    played_at TEXT,
                    total_raw_duration INTEGER,
                    clean_duration INTEGER,
                    total_gifts INTEGER,
                    survivors_count INTEGER,
                    stars INTEGER,
                    player_ids_json TEXT
                );
                INSERT INTO matches SELECT CAST(match_id AS TEXT), game, is_win, server, played_at,
                    total_raw_duration, clean_duration, total_gifts, survivors_count, stars, player_ids_json
                FROM matches_old;
                DROP TABLE matches_old;

                UPDATE match_players SET match_id = CAST(match_id AS TEXT);
                UPDATE match_splits SET match_id = CAST(match_id AS TEXT);
                UPDATE match_goals SET match_id = CAST(match_id AS TEXT);
                UPDATE parser_state SET value = CAST(value AS TEXT);
                PRAGMA foreign_keys = ON;
            """)

    await db.execute("CREATE INDEX IF NOT EXISTS idx_matches_game_win ON matches(game, is_win)")
    await db.commit()


async def match_exists(db: aiosqlite.Connection, match_id: str) -> bool:
    async with db.execute("SELECT 1 FROM matches WHERE match_id = ?", (str(match_id),)) as cur:
        return bool(await cur.fetchone())


async def insert_match_data(db: aiosqlite.Connection, parsed: dict):
    mid = str(parsed["match_id"])
    await db.execute("""
        INSERT INTO matches (
            match_id, game, is_win, is_owned, server, played_at, total_raw_duration,
            clean_duration, total_gifts, survivors_count, stars, player_ids_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        mid, parsed["game"], parsed["is_win"], parsed.get("is_owned", 0), parsed["server"],
        parsed["played_at"], parsed["total_raw_duration"], parsed["clean_duration"],
        parsed["total_gifts"], parsed["survivors_count"],
        parsed["stars"], json.dumps(parsed["all_ids"])
    ))


    for p in parsed["players"]:
        await db.execute("""
            INSERT INTO match_players (match_id, player_id, kills, gifts, deaths, is_winner)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (
            mid, p["player_id"], p["kills"],
            p["gifts"], p["deaths"], p["is_winner"]
        ))

    for s in parsed["splits"]:
        await db.execute("""
            INSERT INTO match_splits (match_id, level_index, level_name, duration, end_time)
            VALUES (?, ?, ?, ?, ?)
        """, (
            mid, s["level_index"], s["level_name"],
            s["duration"], s["end_time"]
        ))

    for g in parsed.get("goals", []):
        await db.execute("""
            INSERT INTO match_goals (match_id, goal_index, goal_name, duration, end_time)
            VALUES (?, ?, ?, ?, ?)
        """, (
            mid, g["goal_index"], g["goal_name"],
            g["duration"], g["end_time"]
        ))

    await db.commit()

