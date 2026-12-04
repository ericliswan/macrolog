"""Dashboard: a Starlette app serving static/ and a JSON API on 127.0.0.1.

The API calls the MCP tool functions, so validation and numbers match the chat exactly.
"""
import csv
import io
import json
import logging
import socket
import sys
import threading
from pathlib import Path

import uvicorn
from mcp.server.mcpserver.exceptions import ToolError
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.middleware import Middleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from . import config, db, stats, timeutil
from . import mcp_server as t

log = logging.getLogger(__name__)
STATIC = Path(__file__).parent / "static"


def _hosts(port: int) -> set[str]:
    return {f"127.0.0.1:{port}", f"localhost:{port}"}


async def guard(request: Request, call_next):
    """§8: exact Host allowlist (blocks DNS rebinding); writes need JSON + our own Origin (blocks CSRF)."""
    hosts = _hosts(request.app.state.port)
    if request.headers.get("host") not in hosts:
        return Response("bad host", 403)
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        if request.headers.get("content-type", "").split(";")[0].strip() != "application/json":
            return Response("content-type must be application/json", 415)
        if request.headers.get("origin") not in {f"http://{h}" for h in hosts}:
            return Response("bad origin", 403)
    return await call_next(request)


async def _call(fn, **kw) -> Response:
    try:
        return Response(await run_in_threadpool(fn, **kw), media_type="application/json")
    except ToolError as e:
        return JSONResponse({"error": str(e)}, 400)


async def _body(request: Request) -> dict:
    try:
        body = await request.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise ToolError("body must be a JSON object")
    return body


def _q(request: Request) -> dict:
    return {k: v for k, v in request.query_params.items() if v != ""}


async def rev(request):
    def get():
        with t._lock:
            return db.get_rev(t.conn())
    return JSONResponse({"rev": await run_in_threadpool(get)})


async def budget(request):
    return await _call(t.get_budget, **_q(request))


async def day(request):
    def streak():
        with t._lock:
            return stats.streak(t.conn(), timeutil.today(t._settings()["day_rollover_hour"]))
    resp = await _call(t.get_day, **_q(request))
    if resp.status_code != 200:
        return resp
    return JSONResponse(json.loads(resp.body) | {"streak": await run_in_threadpool(streak)})  # for the header


async def range_(request):
    q = _q(request)
    if q.get("days") == "all":
        def first():
            with t._lock:
                return t.conn().execute("SELECT MIN(log_date) FROM meals").fetchone()[0]
        start = await run_in_threadpool(first)
        if start is None:
            q = {"days": 1}
        else:
            q = {"start": start, "end": timeutil.today(t._settings()["day_rollover_hour"])}
    return await _call(t.get_summary, **q)


async def settings(request):
    if request.method == "PUT":
        return await _call(t.update_settings, **await _body(request))
    return await _call(t.get_settings)


async def targets(request):
    return await _call(t.set_targets, **await _body(request))


async def _span(request, fn) -> Response:
    """Run stats fn(conn, start, end) for ?start=&end= (the dashboard passes the range it got from /api/range)."""
    q = _q(request)
    try:
        start, end = (timeutil.parse_date(q[k]).isoformat() for k in ("start", "end"))
    except (KeyError, ValueError):
        return JSONResponse({"error": "give start and end as YYYY-MM-DD"}, 400)

    def run():
        with t._lock:
            return fn(t.conn(), start, end)
    return JSONResponse(await run_in_threadpool(run))


async def weights(request):
    if request.method == "GET":
        return await _span(request, stats.weight_chart)
    return await _call(t.log_weight, **await _body(request))


async def top_foods(request):
    return await _span(request, stats.top_foods)


async def days(request):
    return await _call(t.mark_day, date=request.path_params["date"], **await _body(request))


async def delete_meal(request):
    return await _call(t.delete_meal, meal_id=request.path_params["id"])


async def item(request):
    if request.method == "PATCH":
        return await _call(t.update_item, item_id=request.path_params["id"], **await _body(request))
    return await _call(t.delete_item, item_id=request.path_params["id"])


async def meals(request):
    return await _call(t.log_meal, **await _body(request))


async def meal_items(request):
    return await _call(t.add_items, meal_id=request.path_params["id"], **await _body(request))


async def saved_foods(request):
    return await _call(t.list_saved_foods)


EXPORTS = {
    "items": "SELECT m.log_date, m.eaten_at, m.meal_type, m.description, i.name, i.quantity, i.calories, i.protein_g, "
             "i.carbs_g, i.fat_g, i.fibre_g, i.source, i.confidence FROM items i JOIN meals m ON m.id = i.meal_id "
             "ORDER BY m.eaten_at, i.id",
    "weights": "SELECT measured_on, kg, note FROM weights ORDER BY measured_on",
    "targets": "SELECT effective_from, calories, protein_g, carbs_g, fat_g, fibre_g, water_ml, note "
               "FROM targets ORDER BY effective_from",
}


async def export_csv(request):
    table = request.query_params.get("table")
    if table not in EXPORTS:
        return JSONResponse({"error": f"table must be one of {', '.join(EXPORTS)}"}, 400)

    def run():
        with t._lock:
            cur = t.conn().execute(EXPORTS[table])
            out = io.StringIO()
            w = csv.writer(out)
            w.writerow(c[0] for c in cur.description)
            w.writerows(cur)
            return out.getvalue()
    name = f"macrolog-{table}-{timeutil.today(t._settings()['day_rollover_hour'])}.csv"
    return Response(await run_in_threadpool(run), media_type="text/csv",
                    headers={"content-disposition": f'attachment; filename="{name}"'})


async def bad_body(request, exc):
    return JSONResponse({"error": str(exc)}, 400)


def create_app(port: int = config.PORT) -> Starlette:
    app = Starlette(
        routes=[
            Route("/api/rev", rev),
            Route("/api/budget", budget),
            Route("/api/day", day),
            Route("/api/range", range_),
            Route("/api/settings", settings, methods=["GET", "PUT"]),
            Route("/api/targets", targets, methods=["POST"]),
            Route("/api/weights", weights, methods=["GET", "POST"]),
            Route("/api/top-foods", top_foods),
            Route("/api/days/{date}", days, methods=["POST"]),
            Route("/api/meals", meals, methods=["POST"]),
            Route("/api/meals/{id:int}", delete_meal, methods=["DELETE"]),
            Route("/api/meals/{id:int}/items", meal_items, methods=["POST"]),
            Route("/api/items/{id:int}", item, methods=["PATCH", "DELETE"]),
            Route("/api/saved-foods", saved_foods),
            Route("/api/export.csv", export_csv),
            Mount("/", StaticFiles(directory=STATIC, html=True)),
        ],
        middleware=[Middleware(BaseHTTPMiddleware, dispatch=guard)],
        exception_handlers={ToolError: bad_body},
    )
    app.state.port = port
    return app


def _config(port: int) -> uvicorn.Config:
    # log_config=None keeps uvicorn on our stderr logging; its default access log goes to stdout, which is MCP's
    return uvicorn.Config(create_app(port), log_config=None, access_log=False)


def _bind(port: int) -> socket.socket:
    sock = socket.socket()
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)  # quick restarts; still fails if a server is listening
    try:
        sock.bind(("127.0.0.1", port))
    except OSError:
        sock.close()
        raise
    return sock


def start_in_background(port: int = config.PORT) -> int | None:
    """Serve the dashboard from a daemon thread and return its port (0 = any free one), or None if the port is taken."""
    try:
        sock = _bind(port)
    except OSError:
        log.info("port %s is in use, not starting the dashboard", port)
        return None
    port = sock.getsockname()[1]
    server = uvicorn.Server(_config(port))
    threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True, name="dashboard").start()
    log.info("dashboard at http://127.0.0.1:%s", port)
    return port


def main():
    logging.basicConfig(stream=sys.stderr, level=logging.INFO)
    t.conn()
    uvicorn.Server(_config(config.PORT)).run(sockets=[_bind(config.PORT)])


if __name__ == "__main__":
    main()
