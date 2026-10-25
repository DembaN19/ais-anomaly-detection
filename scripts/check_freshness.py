import argparse
import asyncio

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--database-url", required=True)
    parser.add_argument("--max-seconds", type=float, default=120)
    args = parser.parse_args()

    engine = create_async_engine(args.database_url)
    try:
        async with engine.connect() as conn:
            result = await conn.execute(
                text(
                    "SELECT EXTRACT(EPOCH FROM (now() - max(observed_at))) "
                    "FROM serving.vessel_current"
                )
            )
            freshness = result.scalar()
        if freshness is None or float(freshness) > args.max_seconds:
            print(f"FAIL freshness={freshness} max={args.max_seconds}")
            return 1
        print(f"OK freshness={freshness:.3f}s")
        return 0
    finally:
        await engine.dispose()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
