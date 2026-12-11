"""Fakes shared by the DMA pipeline tests (pytest puts this directory on sys.path)."""

import io
import zipfile
from datetime import UTC, date, datetime

import httpx

MINUTE_LIMIT = '{"error":true,"reason":"Minutely API request limit exceeded."}'
DAY_LIMIT = '{"error":true,"reason":"Daily API request limit exceeded. Please try again tomorrow."}'


def weather_response(
    request: httpx.Request, status: int = 200, reason: str = MINUTE_LIMIT
) -> httpx.Response:
    """Fake Open-Meteo: one hourly series per asked location, every value 5.0."""
    if status != 200:
        return httpx.Response(status, text=reason)
    params = request.url.params
    first = date.fromisoformat(params["start_date"])
    last = date.fromisoformat(params["end_date"])
    start_s = int(datetime(first.year, first.month, first.day, tzinfo=UTC).timestamp())
    hours = ((last - first).days + 1) * 24
    variables = params["hourly"].split(",")
    locations = [
        {
            "latitude": float(lat) + 0.01,
            "longitude": float(lon),
            "hourly": {
                "time": [start_s + 3600 * h for h in range(hours)],
                **{name: [5.0] * hours for name in variables},
            },
        }
        for lat, lon in zip(
            params["latitude"].split(","), params["longitude"].split(","), strict=True
        )
    ]
    return httpx.Response(200, json=locations if len(locations) > 1 else locations[0])


HEADER = (
    "# Timestamp,Type of mobile,MMSI,Latitude,Longitude,Navigational status,ROT,SOG,COG,"
    "Heading,IMO,Callsign,Name,Ship type,Cargo type,Width,Length,"
    "Type of position fixing device,Draught,Destination,ETA,Data source type,A,B,C,D"
)
START = date(2025, 3, 1)
IMOS = {219000002: 9321483}  # a valid IMO of its own, so no two vessels share one


def make_csv(day: date, rows: list[tuple[str, int, float, str, str]] | None = None) -> bytes:
    """rows: (hh:mm:ss, mmsi, latitude, name, mobile type); default is the standard day."""

    def row(hms: str, mmsi: int, lat: float, name: str = "TEST", mobile: str = "Class A") -> str:
        return (
            f"{day:%d/%m/%Y} {hms},{mobile},{mmsi},{lat},12.0,Under way using engine,0.0,5.0,"
            f"90.0,90,{IMOS.get(mmsi, 9074729)},OXAB,{name},Cargo,,20,150,GPS,8.5,HAMBURG,,AIS,"
            f"10,140,5,15"
        )

    if rows is not None:
        return "\n".join([HEADER, *(row(*r) for r in rows)]).encode()

    lines = [
        HEADER,
        row("00:20:00", 219000001, 55.0),
        row("23:50:00", 219000001, 55.1),
        row("12:00:00", 219000002, 56.0),
        row("12:00:00", 2190000, 56.0, mobile="Base Station"),
    ]
    return "\n".join(lines).encode()


def make_zip(day: date, csv_bytes: bytes | None = None) -> bytes:
    """Build a day's archive whose bytes depend only on its content.

    The member's timestamp is fixed: with the current time, two downloads of the same day
    a few seconds apart would differ and fail the manifest's SHA-256 check (flaky CI).

    Args:
        day: Day the archive covers (names its CSV member).
        csv_bytes: CSV content; the default day's rows when omitted.

    Returns:
        The ZIP archive's bytes.
    """
    stamp = (day.year, day.month, day.day, 0, 0, 0)
    member = zipfile.ZipInfo(f"aisdk-{day:%Y-%m-%d}.csv", date_time=stamp)
    member.compress_type = zipfile.ZIP_DEFLATED
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(member, csv_bytes or make_csv(day))
    return buffer.getvalue()


class Server:
    """Fake DMA server: serves the days in ``available`` and counts the requests."""

    def __init__(self, available: set[date]):
        self.available = available
        self.requests: list[str] = []
        self.payload_override: dict[date, httpx.Response] = {}
        self.weather_requests: list[httpx.URL] = []
        self.weather_status = 200
        self.weather_reason = MINUTE_LIMIT

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if "open-meteo" in request.url.host:
            self.weather_requests.append(request.url)
            return weather_response(request, self.weather_status, self.weather_reason)
        self.requests.append(request.url.path)
        day = date.fromisoformat(request.url.path.rsplit("aisdk-", 1)[1][:10])
        if day in self.payload_override:
            return self.payload_override[day]
        if day not in self.available:
            return httpx.Response(404)
        return httpx.Response(
            200,
            content=make_zip(day),
            headers={"etag": '"etag-1"', "x-amz-checksum-crc64nvme": "crc=="},
        )
