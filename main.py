

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import HTMLResponse

from digest_share_lite.api import router
from digest_share_lite.db import engine, init_db
from digest_share_lite.renderer import render_studio_page


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db(engine)
    try:
        yield
    finally:
        await engine.dispose()


app = FastAPI(title="Digest Share Lite", lifespan=lifespan)
app.include_router(router)


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
async def open_studio_page() -> str:
    return render_studio_page()