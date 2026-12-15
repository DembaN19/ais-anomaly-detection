from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from prometheus_client import make_asgi_app
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from libs.ais_common.schemas import KPIResponse

from .analytics import ANOMALIES_SQL, NO_ZONE, build_router, fetch_analytics
from .config import Settings
from .gold_ml import build_gold_ml_router
from .repositories import fetch_active, fetch_detail, fetch_kpis, fetch_track
from .security import TOO_BIG, check_production, http_guard, websocket_refusal
from .ws_manager import WebSocketHub
from .zones import build_zone_router

settings = Settings()
check_production(settings)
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


# The interactive docs describe every route: not published in production.
hidden = {"docs_url": None, "redoc_url": None, "openapi_url": None}
docs = hidden if settings.is_production else {}
app = FastAPI(title="AIS Horn of Africa API", version="1.0.0", lifespan=lifespan, **docs)
app.middleware("http")(http_guard(settings))
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_list,
    allow_credentials=False,
    allow_methods=["GET", "OPTIONS"],
    allow_headers=["Content-Type"],
)
app.mount("/metrics", make_asgi_app())
app.include_router(build_router(get_session, settings.analytics_schema, settings.geo_dir))
app.include_router(build_zone_router(settings.geo_dir))
app.include_router(build_gold_ml_router(get_session))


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
async def anomalies(
    hours: int = Query(24, ge=1, le=24 * 90),
    limit: int = Query(200, ge=1, le=2000),
    session: AsyncSession = Depends(get_session),
):
    # Same events as /api/v1/analytics/anomalies: the C01–C15 detectors computed by dbt
    # (previously a separate speed-jump query on serving, which duplicated C05).
    items = await fetch_analytics(
        session,
        settings.analytics_schema,
        ANOMALIES_SQL,
        {"hours": hours, "criterion": None, "mmsi": None, "limit": limit, **NO_ZONE},
    )
    return {"items": items}


@app.websocket("/ws/ais")
async def ais_websocket(websocket: WebSocket) -> None:
    """Live positions: listen only; refused off-origin, without the proxy token or when full."""
    refusal = websocket_refusal(settings, websocket, len(hub.clients))
    if refusal is not None:
        await websocket.close(code=refusal)
        return
    await hub.add(websocket)
    try:
        while True:
            message = await websocket.receive_text()
            if len(message) > settings.ws_max_message_bytes:
                await websocket.close(code=TOO_BIG)
                break
    except WebSocketDisconnect:
        pass
    finally:
        await hub.remove(websocket)
