"""Puts the front end into the server: its API under /api, and the built pages everywhere else."""

from pathlib import Path

from fastapi import APIRouter, Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse

from app.portal import routes_account, routes_admin, routes_bank
from app.portal.auth import same_site

PAGES = Path(__file__).resolve().parents[3] / "frontend" / "dist"


def add_front_end(app: FastAPI, pages: Path = PAGES) -> None:
    api = APIRouter(prefix="/api", dependencies=[Depends(same_site)])
    for routes in (routes_account, routes_admin, routes_bank):
        api.include_router(routes.router)
    app.include_router(api)

    @app.get("/{path:path}", include_in_schema=False)
    async def page(path: str) -> FileResponse:
        if path == "api" or path.startswith("api/"):
            raise HTTPException(404, "There is no such route.")
        root = pages.resolve()
        file = (root / path).resolve()
        if path and file.is_file() and file.is_relative_to(root):
            return FileResponse(file)
        if not (root / "index.html").is_file():
            raise HTTPException(404, "The pages are not built: run npm run build in frontend.")
        return FileResponse(root / "index.html", headers={"Cache-Control": "no-cache"})  # the page finds its own route
