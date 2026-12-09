import os
from typing import Literal
from fastapi import FastAPI, Query
from fastapi.responses import FileResponse
from fastapi.middleware.cors import CORSMiddleware
from analytics import get_filter_options, build_full_analytics

app = FastAPI(title="Event Speedrun Analytics Pro")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "DB", "whitecold.db")


@app.get("/")
async def serve_index():
    return FileResponse(os.path.join(BASE_DIR, "index.html"))


@app.get("/echarts.min.js")
async def serve_echarts():
    return FileResponse(os.path.join(BASE_DIR, "echarts.min.js"))


@app.get("/api/filters")
async def api_filters():
    return await get_filter_options(DB_PATH)


@app.get("/api/stats")
async def api_stats(
    game: str = "all",
    owned: Literal["all", "public", "private"] = "all",
    scope: Literal["my", "global", "all"] = "my",
    stars: int = Query(0, ge=0, le=3),
    server: str = "all",
    player_id: int = 0,
    win_only: bool = True,
    date_from: str = "",
    date_to: str = "",
    min_survivors: int = Query(0, ge=0, le=6)
):
    return await build_full_analytics(
        DB_PATH, game, owned, scope, stars, server, player_id, win_only, date_from, date_to, min_survivors
    )

if __name__ == "__main__":
    import uvicorn
    os.chdir(BASE_DIR)
    uvicorn.run(app, host="0.0.0.0", port=7000)

