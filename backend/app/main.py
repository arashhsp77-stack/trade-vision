import os
import secrets
from datetime import datetime, timezone
from decimal import Decimal

from fastapi import FastAPI, Depends, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import desc, inspect, text
from sqlalchemy.orm import Session

from .database import Base, engine, get_db
from .models import Trade, ToobitSyncState
from .schemas import TradeCreate, TradeClose, TradeOut
from .toobit import ToobitAPIError, sync_toobit_futures


Base.metadata.create_all(bind=engine)


def ensure_trade_columns():
    required = {
        "mark_price": "NUMERIC(30, 12)",
        "unrealized_pnl": "NUMERIC(30, 12)",
    }
    if engine.dialect.name == "postgresql":
        with engine.begin() as connection:
            for name, sql_type in required.items():
                connection.execute(text(
                    f"ALTER TABLE trades ADD COLUMN IF NOT EXISTS {name} {sql_type}"
                ))
    else:
        existing = {column["name"] for column in inspect(engine).get_columns("trades")}
        missing = [(name, sql_type) for name, sql_type in required.items() if name not in existing]
        if missing:
            with engine.begin() as connection:
                for name, sql_type in missing:
                    connection.execute(text(f"ALTER TABLE trades ADD COLUMN {name} {sql_type}"))


ensure_trade_columns()

app = FastAPI(title="TRADE VISION API", version="0.2.0")
origins = [x.strip() for x in os.getenv("CORS_ORIGINS", "http://localhost:3000").split(",")]
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PATCH", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)


def require_admin(authorization: str | None = Header(default=None)):
    expected = os.getenv("ADMIN_API_TOKEN", "")
    if not expected or expected.startswith("CHANGE_ME"):
        raise HTTPException(status_code=503, detail="Admin token is not configured securely.")
    supplied = authorization.removeprefix("Bearer ").strip() if authorization else ""
    if not secrets.compare_digest(supplied, expected):
        raise HTTPException(status_code=401, detail="Invalid admin token.")
    return True


def require_sync_token(x_sync_token: str | None = Header(default=None)):
    expected = os.getenv("TOOBIT_SYNC_TOKEN", "")
    if not expected:
        raise HTTPException(status_code=503, detail="Scheduled sync token is not configured.")
    supplied = x_sync_token or ""
    if not secrets.compare_digest(supplied, expected):
        raise HTTPException(status_code=401, detail="Invalid scheduled sync token.")
    return True


@app.get("/health")
def health():
    return {"status": "ok", "service": "trade-vision-api"}


@app.post("/api/admin/trades", response_model=TradeOut, dependencies=[Depends(require_admin)])
def create_trade(payload: TradeCreate, db: Session = Depends(get_db)):
    public_id = f"{payload.symbol.upper().replace('-', '')}-{secrets.token_hex(3).upper()}"
    trade = Trade(
        public_id=public_id,
        symbol=payload.symbol.upper(),
        side=payload.side,
        timeframe=payload.timeframe,
        leverage=payload.leverage,
        margin_mode=payload.margin_mode,
        entry_price=payload.entry_price,
        quantity=payload.quantity,
        stop_loss=payload.stop_loss,
        take_profit=payload.take_profit,
        notes=payload.notes,
        visibility=payload.visibility,
        status="OPEN",
    )
    db.add(trade)
    db.commit()
    db.refresh(trade)
    return trade


@app.post("/api/admin/trades/{trade_id}/close", response_model=TradeOut, dependencies=[Depends(require_admin)])
def close_trade(trade_id: str, payload: TradeClose, db: Session = Depends(get_db)):
    trade = db.get(Trade, trade_id)
    if not trade:
        raise HTTPException(status_code=404, detail="Trade not found")
    if trade.status != "OPEN":
        raise HTTPException(status_code=409, detail="Trade is already closed")
    entry, qty = Decimal(str(trade.entry_price)), Decimal(str(trade.quantity))
    gross = (payload.exit_price - entry) * qty if trade.side == "LONG" else (entry - payload.exit_price) * qty
    net = gross - payload.fees - payload.funding_fee
    trade.exit_price = payload.exit_price
    trade.fees = payload.fees
    trade.funding_fee = payload.funding_fee
    trade.gross_pnl = gross
    trade.net_pnl = net
    trade.closed_at = payload.closed_at or datetime.now(timezone.utc)
    trade.status = "CLOSED"
    if payload.publish:
        trade.visibility = "PUBLIC"
    db.commit()
    db.refresh(trade)
    return trade


def _run_toobit_sync(db: Session):
    try:
        return sync_toobit_futures(db)
    except ToobitAPIError as exc:
        db.rollback()
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post("/api/admin/toobit/sync", dependencies=[Depends(require_admin)])
def sync_toobit(db: Session = Depends(get_db)):
    return _run_toobit_sync(db)


@app.post("/api/internal/toobit/sync", dependencies=[Depends(require_sync_token)])
def scheduled_toobit_sync(db: Session = Depends(get_db)):
    return _run_toobit_sync(db)


def _trades_since_activation(db: Session):
    state = db.get(ToobitSyncState, "toobit-futures")
    query = db.query(Trade)
    if state is not None:
        started_at = datetime.fromtimestamp(state.activated_at_ms / 1000, tz=timezone.utc)
        query = query.filter(Trade.created_at >= started_at)
    return query


@app.get("/api/admin/trades", response_model=list[TradeOut], dependencies=[Depends(require_admin)])
def admin_trades(db: Session = Depends(get_db)):
    return _trades_since_activation(db).order_by(desc(Trade.created_at)).limit(200).all()


@app.get("/api/public/trades", response_model=list[TradeOut])
def public_trades(db: Session = Depends(get_db)):
    return (
        _trades_since_activation(db)
        .filter(Trade.visibility.in_(["LIVE", "PUBLIC"]))
        .order_by(desc(Trade.created_at))
        .limit(100)
        .all()
    )
