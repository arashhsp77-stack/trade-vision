import hashlib
import hmac
import os
import time
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from urllib.parse import urlencode

import requests
from sqlalchemy import desc
from sqlalchemy.orm import Session

from .models import Trade, ToobitSyncState

BASE_URL = "https://api.toobit.com"
AUTO_SYNC_NOTE = "Toobit auto-sync:"
SYNC_STATE_ID = "toobit-futures"
_exchange_info_cache = {"expires_at": 0.0, "contracts": {}}


class ToobitAPIError(RuntimeError):
    pass


def _credentials() -> tuple[str, str]:
    api_key = os.getenv("TOOBIT_API_KEY", "").strip()
    secret_key = os.getenv("TOOBIT_API_SECRET", "").strip()
    if not api_key or not secret_key:
        raise ToobitAPIError("Toobit API credentials are not configured on the server.")
    return api_key, secret_key


def _signed_get(path: str, extra_params: list[tuple[str, str]] | None = None):
    api_key, secret_key = _credentials()
    params = [
        ("timestamp", str(int(time.time() * 1000))),
        ("recvWindow", "5000"),
    ]
    params.extend(extra_params or [])
    query = urlencode(params)
    signature = hmac.new(
        secret_key.encode("utf-8"),
        query.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    url = f"{BASE_URL}{path}?{query}&signature={signature}"

    try:
        response = requests.get(
            url,
            headers={"X-BB-APIKEY": api_key},
            timeout=(5, 15),
        )
        response.raise_for_status()
        payload = response.json()
    except requests.RequestException as exc:
        raise ToobitAPIError("Could not reach Toobit. Check the API key permissions and try again.") from exc
    except ValueError as exc:
        raise ToobitAPIError("Toobit returned an invalid response.") from exc

    if isinstance(payload, dict):
        code = payload.get("code")
        if code is not None and str(code) not in {"200", "0"}:
            message = str(payload.get("msg") or payload.get("message") or "Request rejected")
            raise ToobitAPIError(f"Toobit rejected the read request: {message}")
        if "data" in payload:
            return payload["data"]
    return payload


def _contract_multipliers() -> dict[str, Decimal]:
    now = time.time()
    if _exchange_info_cache["expires_at"] > now:
        return _exchange_info_cache["contracts"]

    try:
        response = requests.get(f"{BASE_URL}/api/v1/exchangeInfo", timeout=(5, 15))
        response.raise_for_status()
        payload = response.json()
    except (requests.RequestException, ValueError) as exc:
        raise ToobitAPIError("Could not retrieve Toobit contract specifications.") from exc

    contracts = {}
    for item in payload.get("contracts", []) if isinstance(payload, dict) else []:
        symbol = str(item.get("symbol") or "")
        multiplier = item.get("contractMultiplier")
        if symbol and multiplier is not None and not item.get("inverse", False):
            try:
                contracts[symbol] = Decimal(str(multiplier))
            except InvalidOperation:
                continue

    _exchange_info_cache["contracts"] = contracts
    _exchange_info_cache["expires_at"] = now + 6 * 60 * 60
    return contracts


def _decimal(value, default: str = "0") -> Decimal:
    try:
        return Decimal(str(value if value is not None else default))
    except (InvalidOperation, ValueError, TypeError):
        return Decimal(default)


def _datetime_ms(value) -> datetime | None:
    if value in (None, "", 0, "0"):
        return None
    try:
        return datetime.fromtimestamp(int(value) / 1000, tz=timezone.utc)
    except (ValueError, TypeError, OSError):
        return None


def _open_public_id(symbol: str, side: str) -> str:
    digest = hashlib.sha256(f"{symbol}|{side}".encode("utf-8")).hexdigest()[:16].upper()
    return f"TOOBIT-OPEN-{digest}"


def _apply_history_record(
    db: Session,
    item: dict,
    active_keys: set[tuple[str, str]],
    activated_at_ms: int,
) -> tuple[bool, bool]:
    if str(item.get("status", "")).upper() != "CLOSED":
        return False, False

    # Toobit's history startTime filter uses closeTime. Enforce openTime too,
    # so a position opened before activation but closed afterwards is excluded.
    open_time_ms = int(item.get("openTime") or 0)
    if open_time_ms < activated_at_ms:
        return False, False

    history_id = str(item.get("id") or "").strip()
    symbol = str(item.get("symbol") or "").upper()
    side = str(item.get("side") or "").upper()
    if not history_id or not symbol or side not in {"LONG", "SHORT"}:
        return False, False

    public_id = f"TOOBIT-{history_id}"
    trade = db.query(Trade).filter(Trade.public_id == public_id).first()
    was_created = False

    if trade is None and (symbol, side) not in active_keys:
        candidates = (
            db.query(Trade)
            .filter(
                Trade.symbol == symbol,
                Trade.side == side,
                Trade.status == "OPEN",
                Trade.notes.like(f"{AUTO_SYNC_NOTE}%"),
            )
            .order_by(desc(Trade.opened_at))
            .all()
        )
        close_time = _datetime_ms(item.get("closeTime"))
        for candidate in candidates:
            candidate_open_time = candidate.opened_at
            if candidate_open_time and candidate_open_time.tzinfo is None:
                candidate_open_time = candidate_open_time.replace(tzinfo=timezone.utc)
            if close_time is None or candidate_open_time is None or candidate_open_time <= close_time:
                trade = candidate
                break

    if trade is None:
        trade = Trade(
            public_id=public_id,
            exchange="TOOBIT",
            symbol=symbol,
            side=side,
            visibility="PRIVATE",
            status="CLOSED",
            opened_at=_datetime_ms(item.get("openTime")) or datetime.now(timezone.utc),
            notes=f"Imported from Toobit Futures. History position ID: {history_id}",
        )
        db.add(trade)
        was_created = True
    else:
        trade.public_id = public_id

    trade.exchange = "TOOBIT"
    trade.symbol = symbol
    trade.side = side
    trade.status = "CLOSED"
    trade.visibility = trade.visibility or "PRIVATE"
    trade.entry_price = _decimal(item.get("openAvgPrice"))
    trade.exit_price = _decimal(item.get("closeAvgPrice"))
    # The V1 historyPositions response is already expressed in underlying asset units.
    trade.quantity = _decimal(item.get("position"))
    trade.leverage = _decimal(item.get("leverage")) or None
    margin_type = str(item.get("marginType") or "").upper()
    trade.margin_mode = "CROSS" if margin_type in {"CROSS", "CROSSED"} else ("ISOLATED" if margin_type else None)
    trade.fees = _decimal(item.get("openFee")) + _decimal(item.get("closeFee"))
    trade.funding_fee = Decimal("0")
    trade.gross_pnl = _decimal(item.get("realizedPnlWithoutFee")) if item.get("realizedPnlWithoutFee") is not None else None
    trade.net_pnl = _decimal(item.get("realizedPnL")) if item.get("realizedPnL") is not None else None
    trade.opened_at = _datetime_ms(item.get("openTime")) or trade.opened_at
    trade.closed_at = _datetime_ms(item.get("closeTime")) or trade.closed_at
    trade.mark_price = None
    trade.unrealized_pnl = None
    if not (trade.notes or "").startswith(AUTO_SYNC_NOTE):
        trade.notes = f"Imported from Toobit Futures. History position ID: {history_id}"
    return was_created, True


def sync_toobit_futures(db: Session) -> dict:
    positions = _signed_get("/api/v1/futures/positions")
    if not isinstance(positions, list):
        raise ToobitAPIError("Toobit returned an unexpected Futures positions format.")

    current_position_items = []
    current_keys: set[tuple[str, str]] = set()
    for item in positions:
        symbol = str(item.get("symbol") or "").upper()
        side = str(item.get("side") or "").upper()
        contracts = _decimal(item.get("position"))
        if symbol and side in {"LONG", "SHORT"} and contracts > 0:
            current_position_items.append(item)
            current_keys.add((symbol, side))

    state = db.get(ToobitSyncState, SYNC_STATE_ID)
    first_sync = state is None
    if first_sync:
        # The first successful sync is the forward-only activation boundary.
        # Any positions already open at this instant are deliberately excluded.
        state = ToobitSyncState(
            id=SYNC_STATE_ID,
            activated_at_ms=int(time.time() * 1000),
            baseline_open_keys=[f"{symbol}|{side}" for symbol, side in sorted(current_keys)],
        )
        db.add(state)
        db.flush()

    activated_at_ms = int(state.activated_at_ms)
    baseline_keys = set(state.baseline_open_keys or [])
    baseline_keys = {
        key for key in baseline_keys
        if tuple(key.split("|", 1)) in current_keys
    }
    state.baseline_open_keys = sorted(baseline_keys)

    # The history endpoint filters by closeTime; _apply_history_record also
    # checks openTime so no position opened before activation can be imported.
    history = _signed_get(
        "/api/v1/futures/historyPositions",
        [("startTime", str(activated_at_ms)), ("limit", "1000")],
    )
    if not isinstance(history, list):
        raise ToobitAPIError("Toobit returned an unexpected Futures history format.")

    multipliers = _contract_multipliers()
    active_keys: set[tuple[str, str]] = set()
    open_count = 0
    skipped_pre_activation = len(baseline_keys)

    for item in current_position_items:
        symbol = str(item.get("symbol") or "").upper()
        side = str(item.get("side") or "").upper()
        key = (symbol, side)
        if f"{symbol}|{side}" in baseline_keys:
            continue

        multiplier = multipliers.get(symbol)
        if multiplier is None:
            raise ToobitAPIError(f"Missing linear contract multiplier for {symbol}; position was not imported.")
        quantity = _decimal(item.get("position")) * multiplier
        if quantity <= 0:
            continue

        active_keys.add(key)
        public_id = _open_public_id(symbol, side)
        trade = db.query(Trade).filter(Trade.public_id == public_id).first()
        if trade is None:
            trade = Trade(
                public_id=public_id,
                exchange="TOOBIT",
                symbol=symbol,
                side=side,
                status="OPEN",
                visibility="PRIVATE",
                entry_price=_decimal(item.get("avgPrice")),
                quantity=quantity,
                opened_at=datetime.now(timezone.utc),
                notes=f"{AUTO_SYNC_NOTE} Futures position {symbol} {side}",
            )
            db.add(trade)

        trade.exchange = "TOOBIT"
        trade.symbol = symbol
        trade.side = side
        trade.status = "OPEN"
        trade.entry_price = _decimal(item.get("avgPrice"))
        trade.quantity = quantity
        trade.leverage = _decimal(item.get("leverage")) or None
        margin_type = str(item.get("marginType") or "").upper()
        trade.margin_mode = "CROSS" if margin_type in {"CROSS", "CROSSED"} else ("ISOLATED" if margin_type else None)
        trade.mark_price = _decimal(item.get("markPrice") or item.get("lastPrice")) or None
        trade.unrealized_pnl = _decimal(item.get("unrealizedPnL"))
        trade.notes = f"{AUTO_SYNC_NOTE} Futures position {symbol} {side}"
        open_count += 1

    db.flush()

    closed_created = 0
    closed_seen = 0
    for item in history:
        created, handled = _apply_history_record(db, item, active_keys, activated_at_ms)
        closed_created += int(created)
        closed_seen += int(handled)

    db.commit()
    return {
        "status": "ok",
        "exchange": "TOOBIT",
        "market": "USDT-M FUTURES",
        "open_positions": open_count,
        "closed_positions_imported": closed_created,
        "closed_positions_seen": closed_seen,
        "pre_activation_positions_excluded": skipped_pre_activation,
        "activated_at": datetime.fromtimestamp(activated_at_ms / 1000, tz=timezone.utc).isoformat(),
        "read_only": True,
    }
