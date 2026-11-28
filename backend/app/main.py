from collections.abc import Iterator
from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, HTTPException
from fastapi.responses import JSONResponse
from mangum import Mangum
from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import SQLAlchemyError

from app import queries
from app.config import settings
from app.db import get_engine
from app.schemas import HealthOut, RadarOut, TicketOut

app = FastAPI(
    title="Ticket Radar API",
    version=settings.app_version,
    docs_url="/api/docs",
    openapi_url="/api/openapi.json",
)
api = APIRouter(prefix="/api")


def engine_dep() -> Engine:
    try:
        return get_engine()
    except RuntimeError as err:  # DATABASE_URL missing: a deploy problem, not a client error
        raise HTTPException(status_code=503, detail=str(err)) from err


def connection(engine: Annotated[Engine, Depends(engine_dep)]) -> Iterator[Connection]:
    with engine.connect() as conn:
        yield conn


Conn = Annotated[Connection, Depends(connection)]


@api.get("/health", response_model=HealthOut, response_model_by_alias=True)
def health(engine: Annotated[Engine, Depends(engine_dep)]):
    database = "ok"
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except SQLAlchemyError:
        database = "unreachable"
    body = HealthOut(
        status="ok" if database == "ok" else "degraded",
        version=settings.app_version,
        commit=settings.app_commit,
        database=database,
    )
    return JSONResponse(body.model_dump(by_alias=True), status_code=200 if database == "ok" else 503)


@api.get("/radar", response_model=RadarOut, response_model_exclude_none=True)
def radar(conn: Conn):
    """Everything the radar draws on load: tables and services, tickets, past projects."""
    return RadarOut(
        sources=queries.fetch_sources(conn),
        tickets=queries.fetch_tickets(conn),
        history=queries.fetch_history(conn),
    )


@api.get("/tickets", response_model=list[TicketOut], response_model_exclude_none=True)
def list_tickets(conn: Conn):
    return queries.fetch_tickets(conn)


@api.get("/tickets/{ticket_id}", response_model=TicketOut, response_model_exclude_none=True)
def get_ticket(ticket_id: str, conn: Conn):
    found = queries.fetch_tickets(conn, ticket_id)
    if not found:
        raise HTTPException(status_code=404, detail=f"No ticket {ticket_id}")
    return found[0]


app.include_router(api)

# Entry point for AWS Lambda behind API Gateway (HTTP API).
handler = Mangum(app, lifespan="off")
