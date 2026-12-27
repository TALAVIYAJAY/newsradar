import os
import sys

_API_DIR = os.path.dirname(os.path.abspath(__file__))
if _API_DIR not in sys.path:
    sys.path.insert(0, _API_DIR)

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from db import get_db_mode, init_db

load_dotenv(".env.local")
load_dotenv()

app = FastAPI(
    title="NewsRadar API",
    description="24/7 Multilingual News Monitoring, Translation, Sentiment & Alert Platform.",
    version="0.1.0",
    docs_url="/api/py/docs",
    openapi_url="/api/py/openapi.json",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    if isinstance(exc, HTTPException):
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})
    return JSONResponse(
        status_code=500,
        content={"detail": f"Server error: {type(exc).__name__}: {str(exc)[:300]}"},
    )


@app.get("/api/py/health")
def health_check():
    return {
        "status": "healthy",
        "service": "NewsRadar",
        "version": "0.1.0",
        "db_mode": get_db_mode(),
        "has_gemini_key": bool(os.getenv("GEMINI_API_KEY")),
    }


@app.get("/api/py/init")
def initialize_database():
    init_db()
    return {"initialized": True, "db_mode": get_db_mode()}
