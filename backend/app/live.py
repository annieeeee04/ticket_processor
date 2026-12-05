"""Pushing changes to open pages instead of having them poll.

Before this, every open radar page asked the API to scan every 3 seconds: about 29,000 Lambda
calls a day per tab, and the database never got to sleep. Now:

- Detection is event-driven. A change made through the API (today: the simulated team
  changes) is scanned for in the same request. Changes made elsewhere (a real catalog) would
  arrive the same way, from the catalog's own change events (e.g. EventBridge rules on DDL
  events) calling the scan task; the hourly schedule is only a safety net.
- Delivery is pushed. Pages open a WebSocket to API Gateway (/live on the same CloudFront
  domain). When something changes, the API sends every open page one small message saying
  what changed ("alerts", "log", ...), and the page refetches just that. API Gateway keeps the
  connections; this module only remembers their ids in `live_connections`.

Without LIVE_ENDPOINT (locally, or before EnableLive is on) nothing is pushed and the page
falls back to checking every minute while it is visible.
"""

import json
import logging
from collections.abc import Iterable

from sqlalchemy import Connection, delete, insert, select

from app.config import settings
from app.tables import live_connections

log = logging.getLogger(__name__)

_client = None


def _management_client():
    """API Gateway's management API, which posts to a connection. boto3 ships with Lambda."""
    global _client
    if _client is None:
        import boto3

        _client = boto3.client("apigatewaymanagementapi", endpoint_url=settings.live_endpoint)
    return _client


def connected(conn: Connection, connection_id: str) -> None:
    conn.execute(insert(live_connections).values(id=connection_id))


def disconnected(conn: Connection, connection_id: str) -> None:
    conn.execute(delete(live_connections).where(live_connections.c.id == connection_id))


def broadcast(conn: Connection, what: Iterable[str], client=None) -> int:
    """Tell every open page what changed. Returns how many got the message.

    Pages that have gone away (API Gateway answers 410 Gone) are forgotten.
    """
    if not settings.live_endpoint and client is None:
        return 0
    client = client or _management_client()
    data = json.dumps({"type": "changed", "what": sorted(set(what))}).encode()
    sent, gone = 0, []
    for (connection_id,) in conn.execute(select(live_connections.c.id)):
        try:
            client.post_to_connection(ConnectionId=connection_id, Data=data)
            sent += 1
        except Exception as err:  # noqa: BLE001 (boto3's GoneException or a network error)
            if getattr(err, "response", {}).get("Error", {}).get("Code") == "GoneException":
                gone.append(connection_id)
            else:
                log.warning("Could not push to %s: %s", connection_id, err)
    if gone:
        conn.execute(delete(live_connections).where(live_connections.c.id.in_(gone)))
    return sent


def _signed_in(event: dict) -> bool:
    """The WebSocket upgrade carries the page's cookies (CloudFront forwards them)."""
    from http.cookies import SimpleCookie

    from app import access

    headers = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
    jar = SimpleCookie(headers.get("cookie", ""))
    return access.COOKIE in jar and access.verify(jar[access.COOKIE].value) is not None


def handle(event: dict, engine) -> dict:
    """The WebSocket routes ($connect, $disconnect, $default), from backend/index.py."""
    ctx = event["requestContext"]
    kind, connection_id = ctx.get("eventType"), ctx["connectionId"]
    if kind == "CONNECT" and not _signed_in(event):
        return {"statusCode": 401}  # only signed-in pages get pushes
    with engine.begin() as conn:
        if kind == "CONNECT":
            connected(conn, connection_id)
        elif kind == "DISCONNECT":
            disconnected(conn, connection_id)
    # Pages never need to send anything; a stray message is simply accepted.
    return {"statusCode": 200}
