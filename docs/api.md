# API v1

- GET `/health/live`
- GET `/health/ready`
- GET `/api/v1/vessels/active?limit=&offset=&freshness_minutes=`
- GET `/api/v1/vessels/{mmsi}`
- GET `/api/v1/vessels/{mmsi}/track?hours=&limit=`
- GET `/api/v1/kpis`
- GET `/api/v1/anomalies`
- WS `/ws/ais`

The API is the only interface consumed by the frontend.
