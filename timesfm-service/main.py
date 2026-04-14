"""TimesFM prediction microservice — FastAPI app.

Endpoints:
    GET  /health          — liveness + model status
    POST /predict         — single symbol prediction
    POST /predict/batch   — batch prediction for multiple symbols
"""

import logging
import sys
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from config import ServiceSettings
from model import load_model, is_ready, predict

# Logging to stderr (same convention as main project)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    stream=sys.stderr,
)
logger = logging.getLogger(__name__)

settings = ServiceSettings()


# ---------------------------------------------------------------------------
# Lifespan: load model once at startup
# ---------------------------------------------------------------------------

@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Starting TimesFM service on port %d", settings.port)
    load_model(settings)
    yield
    logger.info("TimesFM service shutting down")


app = FastAPI(
    title="TimesFM Prediction Service",
    version="0.1.0",
    lifespan=lifespan,
)


# ---------------------------------------------------------------------------
# Request / Response models
# ---------------------------------------------------------------------------

class PredictRequest(BaseModel):
    symbol: str
    close_prices: list[float] = Field(..., min_length=30)
    horizon: int = Field(default=5, ge=1, le=30)


class BatchItem(BaseModel):
    symbol: str
    close_prices: list[float] = Field(..., min_length=30)
    horizon: int = Field(default=5, ge=1, le=30)


class BatchRequest(BaseModel):
    symbols: list[BatchItem] = Field(..., min_length=1, max_length=40)


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@app.get("/health")
def health():
    """Liveness check — returns model readiness and device info."""
    return {
        "status": "ok" if is_ready() else "loading",
        "model_ready": is_ready(),
        "device": settings.device,
        "model_id": settings.model_id,
    }


@app.post("/predict")
def predict_single(req: PredictRequest):
    """Generate forecast for a single symbol."""
    if not is_ready():
        raise HTTPException(status_code=503, detail="Model not ready")

    t0 = time.time()
    try:
        result = predict(
            symbol=req.symbol,
            close_prices=req.close_prices,
            horizon=req.horizon,
        )
        result["inference_ms"] = int((time.time() - t0) * 1000)
        return result
    except Exception as exc:
        logger.error("Prediction failed for %s: %s", req.symbol, exc)
        raise HTTPException(status_code=500, detail=str(exc))


@app.post("/predict/batch")
def predict_batch(req: BatchRequest):
    """Generate forecasts for multiple symbols."""
    if not is_ready():
        raise HTTPException(status_code=503, detail="Model not ready")

    t0 = time.time()
    results = []
    errors = []

    for item in req.symbols:
        try:
            result = predict(
                symbol=item.symbol,
                close_prices=item.close_prices,
                horizon=item.horizon,
            )
            results.append(result)
        except Exception as exc:
            logger.error("Batch prediction failed for %s: %s", item.symbol, exc)
            errors.append({"symbol": item.symbol, "error": str(exc)})

    return {
        "predictions": results,
        "errors": errors,
        "total": len(req.symbols),
        "success": len(results),
        "failed": len(errors),
        "duration_ms": int((time.time() - t0) * 1000),
    }


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "main:app",
        host=settings.host,
        port=settings.port,
        log_level="info",
    )
