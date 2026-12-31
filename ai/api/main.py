from contextlib import asynccontextmanager
from fastapi import FastAPI
from .scheduling import pools
from .qa import router


@asynccontextmanager
async def lifespan(app):
    with pools():
        yield


app = FastAPI(title="DocForge AI", lifespan=lifespan)
app.include_router(router)


@app.get("/health")
def health():
    return {"status": "UP"}
