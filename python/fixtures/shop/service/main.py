from fastapi import FastAPI

from service.config import settings
from service.routes import items

app = FastAPI()
app.include_router(items.router, prefix=settings.API_PREFIX)


@app.get("/health")
def health():
    return {"ok": True}
