from fastapi import FastAPI
from .qa import router

app = FastAPI(title="DocForge AI")
app.include_router(router)


@app.get("/health")
def health():
    return {"status": "UP"}
