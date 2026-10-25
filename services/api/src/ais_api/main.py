from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from prometheus_client import make_asgi_app
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from libs.ais_common.schemas import KPIResponse

from .config import Settings
from .repositories import fetch_active, fetch_detail, fetch_kpis, fetch_track
from .ws_manager import WebSocketHub

settings = Settings()
engine = create_async_engine(
    settings.database_url, pool_pre_ping=True, pool_size=10, max_overflow=20
)
session_factory = async_sessionmaker(engine, expire_on_commit=False)
hub = WebSocketHub(settings.redis_url, settings.redis_channel)


async def get_session():
    async with session_factory() as session:
        yield session


@asynccontextmanager
async def lifespan(_: FastAPI):
    await hub.start()
    yield
    await hub.stop()
    await engine.dispose()


app = FastAPI(title="AIS Horn of Africa API", version="1.0.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_list,
    allow_credentials=True,
    allow_methods=["GET", "OPTIONS"],
    allow_headers=["*"],
)
app.mount("/metrics", make_asgi_app())


@app.get("/health/live")
async def live() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/health/ready")
async def ready(session: AsyncSession = Depends(get_session)) -> dict[str, str]:
    try:
        await session.execute(__import__("sqlalchemy").text("select 1"))
        return {"status": "ready"}
    except Exception as exc:
        raise HTTPException(status_code=503, detail="database unavailable") from exc


@app.get("/api/v1/vessels/active")
async def active_vessels(
    limit: int = Query(1000, ge=1, le=5000),
    offset: int = Query(0, ge=0),
    freshness_minutes: int = Query(15, ge=1, le=1440),
    session: AsyncSession = Depends(get_session),
):
    items = await fetch_active(session, limit, offset, freshness_minutes)
    return {"items": items, "count": len(items), "limit": limit, "offset": offset}


@app.get("/api/v1/vessels/{mmsi}")
async def vessel_detail(mmsi: int, session: AsyncSession = Depends(get_session)):
    item = await fetch_detail(session, mmsi)
    if not item:
        raise HTTPException(status_code=404, detail="vessel not found")
    return item


@app.get("/api/v1/vessels/{mmsi}/track")
async def vessel_track(
    mmsi: int,
    hours: int = Query(24, ge=1, le=168),
    limit: int = Query(5000, ge=1, le=20000),
    session: AsyncSession = Depends(get_session),
):
    return {"items": await fetch_track(session, mmsi, hours, limit)}


@app.get("/api/v1/kpis", response_model=KPIResponse)
async def kpis(session: AsyncSession = Depends(get_session)):
    row = await fetch_kpis(session)
    return {
        "active_vessels": int(row.get("active_vessels") or 0),
        "average_speed_knots": float(row["average_speed_knots"])
        if row.get("average_speed_knots") is not None
        else None,
        "vessels_with_destination": int(row.get("vessels_with_destination") or 0),
        "stale_vessels": int(row.get("stale_vessels") or 0),
        "freshness_seconds": float(row["freshness_seconds"])
        if row.get("freshness_seconds") is not None
        else None,
    }


@app.get("/api/v1/anomalies")
async def anomalies(session: AsyncSession = Depends(get_session)):
    # Baseline opérationnel : changements de vitesse très importants sur les dernières positions.
    from sqlalchemy import text

    query = text("""
        with ordered as (
          select mmsi, observed_at, sog_knots,
                 lag(sog_knots) over(partition by mmsi order by observed_at) as previous_sog
          from serving.vessel_position_events
          where observed_at >= now() - interval '30 minutes'
        )
        select mmsi, observed_at, sog_knots, previous_sog
        from ordered
        where previous_sog is not null and abs(sog_knots - previous_sog) >= 15
        order by observed_at desc limit 200
    """)
    result = await session.execute(query)
    return {"items": [dict(row._mapping) for row in result]}


@app.websocket("/ws/ais")
async def ais_websocket(websocket: WebSocket):
    await hub.add(websocket)
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        await hub.remove(websocket)
