"""토스증권 브로커 어댑터.

공식 스펙(research/toss.json) 준수:
- 금액 기반 시장가 매수: `orderAmount` (USD 소수 2자리) — US MARKET 전용
- 소수점 수량 시장가 매도: `quantity` (소수 6자리) — MARKET+SELL 전용
- `clientOrderId` 멱등키 (10분, ≤36자)
- 금액·소수점 주문 접수 창: 정규장 시작 ~ 종료 1시간 전(15:00 ET)
- 계좌 헤더 `X-Tossinvest-Account` 필수
- 실주문은 `LIVE_ORDERS=true` + `state/ARMED` 둘 다 있을 때만
"""

from __future__ import annotations

import logging
import time
from datetime import datetime
from decimal import Decimal
from typing import Callable, Mapping

from ..clock import now_et, parse_iso
from ..models import (
    ORDER_STATUS_FILLED,
    ORDER_STATUS_PARTIAL,
    ORDER_STATUS_PENDING,
    ORDER_STATUS_REJECTED,
    AccountState,
    OrderRequest,
    OrderResult,
    PositionView,
)
from ..numeric import ZERO, dec, money_down, qty6
from ..safety import SafetyLock
from ..marketdata.toss import TossApiError, TossClient
from .base import OrderRejected

LOG = logging.getLogger(__name__)

FINAL_ORDER_STATUSES = {"FILLED", "CANCELED", "REJECTED", "CANCEL_REJECTED", "REPLACE_REJECTED", "REPLACED"}


def _extract_cash_buying_power(payload: object, *, currency: str) -> Decimal:
    if not isinstance(payload, Mapping):
        LOG.warning("토스 buying-power(%s) 응답 형식 이상: %s", currency, type(payload).__name__)
        return ZERO
    raw = payload.get("cashBuyingPower")
    if raw not in (None, ""):
        val = dec(raw)
        if val == ZERO and any(
            payload.get(k) not in (None, "", "0", "0.0", "0.00", 0)
            for k in ("buyingPower", "orderableAmount", "withdrawableAmount", "availableCash")
        ):
            LOG.warning("토스 buying-power(%s) cashBuyingPower=0 이지만 다른 잔고 키 존재: %s", currency, dict(payload))
        return val
    for key in ("orderableAmount", "availableCash", "buyingPower"):
        if payload.get(key) not in (None, ""):
            LOG.warning("토스 buying-power(%s) cashBuyingPower 누락 — %s 사용", currency, key)
            return dec(payload[key])
    LOG.warning("토스 buying-power(%s) 잔고 키 없음: %s", currency, list(payload.keys()))
    return ZERO


class TossBroker:
    name = "live"

    def __init__(
        self,
        client: TossClient,
        safety: SafetyLock,
        *,
        min_order_usd: Decimal = Decimal("10.00"),
        session_provider: Callable[[datetime], object | None] | None = None,
        fractional_close_buffer_min: int = 60,
        allow_fractional_premarket_sell: bool = False,
        clock: Callable[[], datetime] = now_et,
        sleep: Callable[[float], None] = time.sleep,
        fill_poll_attempts: int = 2,
        fill_poll_interval: float = 1.0,
    ) -> None:
        self.client = client
        self.safety = safety
        self.min_order_usd = min_order_usd
        self.session_provider = session_provider
        self.fractional_close_buffer_min = fractional_close_buffer_min
        self.allow_fractional_premarket_sell = allow_fractional_premarket_sell
        self._clock = clock
        self._sleep = sleep
        self.fill_poll_attempts = fill_poll_attempts
        self.fill_poll_interval = fill_poll_interval
        self._orders: dict[str, OrderResult] = {}

    # ------------------------------------------------------------------ 계좌
    def account(self) -> AccountState:
        cash_payload = self.client.get("/api/v1/buying-power", params={"currency": "USD"}, needs_account=True)
        cash = _extract_cash_buying_power(cash_payload, currency="USD")
        holdings = self.client.get("/api/v1/holdings", needs_account=True) or {}
        views: dict[str, PositionView] = {}
        market_value = ZERO
        for item in holdings.get("items") or []:
            if str(item.get("currency", "")).upper() != "USD":
                continue
            try:
                view = PositionView(
                    symbol=str(item["symbol"]).upper(),
                    qty=dec(item["quantity"]),
                    avg_price=dec(item["averagePurchasePrice"]),
                    last_price=dec(item["lastPrice"]) if item.get("lastPrice") else None,
                    currency="USD",
                )
            except (KeyError, TypeError, ValueError) as exc:
                LOG.warning("토스 보유 종목 파싱 실패 %s: %s", item, exc)
                continue
            views[view.symbol] = view
            market_value += view.market_value()
        return AccountState(
            cash_usd=cash,
            equity_usd=cash + market_value,
            positions=views,
            as_of=self._clock(),
        )

    # ------------------------------------------------------------------ 주문
    def _assert_fractional_window(self, now: datetime, side: str = "BUY") -> None:
        if self.session_provider is None:
            return
        try:
            window = self.session_provider(now)
        except Exception as exc:  # noqa: BLE001 - 세션 확인 실패는 주문 거부
            raise OrderRejected("session-unavailable", f"세션 확인 실패: {exc}") from exc
        if window is None:
            raise OrderRejected("order-hours-closed", "휴장일에는 주문할 수 없습니다")
        if window.fractional_sell_allowed(now, self.fractional_close_buffer_min):
            return
        if side == "SELL" and self.allow_fractional_premarket_sell and window.is_premarket(now):
            # ALLOW_FRACTIONAL_PREMARKET_SELL=true — 프리마켓 소수점 매도를 허용한다.
            return
        raise OrderRejected(
            "amount-order-outside-regular-hours",
            "금액·소수점 주문은 정규장 시작 ~ 종료 1시간 전(15:00 ET)까지만 접수됩니다",
        )

    def _build_payload(self, request: OrderRequest) -> dict[str, object]:
        payload: dict[str, object] = {
            "clientOrderId": request.client_order_id,
            "symbol": request.symbol.upper(),
            "side": request.side,
            "orderType": "MARKET",
        }
        if request.side == "BUY":
            if request.amount_usd is None:
                raise OrderRejected("invalid-request", "v3.3 매수는 금액(orderAmount) 기반입니다")
            amount = money_down(request.amount_usd)
            if amount < self.min_order_usd:
                raise OrderRejected("min-order-amount", f"최소 주문 금액 ${self.min_order_usd} 미만입니다")
            payload["orderAmount"] = str(amount)
        else:
            if request.qty is None or request.qty <= ZERO:
                raise OrderRejected("invalid-request", "매도 수량이 없습니다")
            payload["quantity"] = str(qty6(request.qty))
        return payload

    def place_order(self, request: OrderRequest) -> OrderResult:
        self.safety.assert_live()
        now = self._clock()
        try:
            self._assert_fractional_window(now, request.side)
            payload = self._build_payload(request)
        except OrderRejected as exc:
            LOG.warning("토스 주문 사전 검증 거부 %s: %s", exc.code, exc.message)
            return OrderResult(
                client_order_id=request.client_order_id,
                status=ORDER_STATUS_REJECTED,
                error_code=exc.code,
                message=exc.message,
                filled_at=now,
            )
        try:
            response = self._submit(payload)
        except TossApiError as exc:
            LOG.warning("토스 주문 거부 %s %s: %s", request.symbol, exc.code, exc.message)
            return OrderResult(
                client_order_id=request.client_order_id,
                status=ORDER_STATUS_REJECTED,
                error_code=exc.code,
                message=exc.message,
                filled_at=now,
            )
        order_id = str((response or {}).get("orderId", ""))
        if not order_id:
            return OrderResult(
                client_order_id=request.client_order_id,
                status=ORDER_STATUS_REJECTED,
                error_code="missing-order-id",
                message="주문 응답에 orderId 가 없습니다",
                filled_at=now,
            )
        return self._sync(order_id, request.client_order_id)

    def _submit(self, payload: Mapping[str, object]) -> object:
        last_error: TossApiError | None = None
        for attempt in range(2):  # 409 request-in-progress 는 같은 키로 재시도
            try:
                return self.client.post("/api/v1/orders", json_body=payload, needs_account=True)
            except TossApiError as exc:
                if exc.code == "request-in-progress" and attempt == 0:
                    last_error = exc
                    self._sleep(self.fill_poll_interval)
                    continue
                raise
        if last_error is not None:  # pragma: no cover
            raise last_error
        raise OrderRejected("order-submit-failed", "주문 전송 실패")  # pragma: no cover

    def _sync(self, order_id: str, client_order_id: str) -> OrderResult:
        result: OrderResult | None = None
        for attempt in range(self.fill_poll_attempts):
            detail = self.client.get(f"/api/v1/orders/{order_id}", needs_account=True)
            result = self._parse_order(detail or {}, client_order_id)
            if result.status in FINAL_ORDER_STATUSES:
                return result
            if attempt + 1 < self.fill_poll_attempts:
                self._sleep(self.fill_poll_interval)
        assert result is not None
        return result

    @staticmethod
    def _parse_order(order: Mapping, client_order_id: str) -> OrderResult:
        execution = order.get("execution") or {}
        status = str(order.get("status", ORDER_STATUS_PENDING))
        mapped = {
            "FILLED": ORDER_STATUS_FILLED,
            "PARTIAL_FILLED": ORDER_STATUS_PARTIAL,
        }.get(status, status)
        filled = dec(execution.get("filledQuantity") or 0)
        filled_at = execution.get("filledAt")
        return OrderResult(
            client_order_id=client_order_id,
            status=mapped,
            broker_order_id=str(order.get("orderId", "")) or None,
            filled_qty=filled,
            avg_price=dec(execution["averageFilledPrice"]) if execution.get("averageFilledPrice") else None,
            filled_amount=dec(execution["filledAmount"]) if execution.get("filledAmount") else None,
            commission=dec(execution.get("commission") or 0),
            tax=dec(execution.get("tax") or 0),
            filled_at=parse_iso(filled_at) if filled_at else None,
            message=str(order.get("rejectReason", "") or ""),
        )

    def get_order(self, broker_order_id: str) -> OrderResult | None:
        cached = self._orders.get(broker_order_id)
        if cached is not None:
            return cached
        try:
            detail = self.client.get(f"/api/v1/orders/{broker_order_id}", needs_account=True)
        except TossApiError as exc:
            LOG.warning("주문 조회 실패 %s: %s", broker_order_id, exc)
            return None
        result = self._parse_order(detail or {}, "")
        self._orders[broker_order_id] = result
        return result

    def update_prices(self, prices: Mapping[str, object]) -> None:
        return None

    # ------------------------------------------------------- 미체결 주문 조회
    def open_orders(self, symbol: str | None = None) -> list[Mapping[str, object]]:
        """진행 중(OPEN) 주문 — 수동 매도 대조와 중복 주문 방지에 쓴다."""
        params: dict[str, object] = {"status": "OPEN"}
        if symbol:
            params["symbol"] = symbol.upper()
        payload = self.client.get("/api/v1/orders", params=params, needs_account=True) or {}
        orders = payload.get("orders") if isinstance(payload, Mapping) else None
        return [item for item in (orders or []) if isinstance(item, Mapping)]

    def cancel_open_orders(self, symbol: str) -> list[str]:
        """해당 종목의 미체결 주문을 모두 취소한다(반대 방향 주문 409 방지)."""
        canceled: list[str] = []
        for item in self.open_orders(symbol):
            order_id = str(item.get("orderId") or "")
            if not order_id:
                continue
            try:
                self.client.post(f"/api/v1/orders/{order_id}/cancel", json_body={}, needs_account=True)
            except TossApiError as exc:
                LOG.warning("미체결 주문 취소 실패 %s (%s): %s", symbol, order_id, exc)
                continue
            canceled.append(order_id)
        return canceled


class TossKrBroker:
    """토스증권 국내주식(코스피) 브로커 — 원화 예수금 · 정수 1주 시장가 주문.

    같은 계좌(`X-Tossinvest-Account`)의 원화 예수금을 따로 쓴다. 국내주식은 소수점 주문이
    없으므로 매수는 `quantity`(정수) 기반 주문이고, `orderAmount` 는 쓰지 않는다.
    """

    name = "live-kr"

    def __init__(
        self,
        client: TossClient,
        safety: SafetyLock,
        *,
        min_order_krw: Decimal = Decimal("1000"),
        session_provider: Callable[[datetime], object | None] | None = None,
        clock: Callable[[], datetime] = now_et,
        sleep: Callable[[float], None] = time.sleep,
        fill_poll_attempts: int = 2,
        fill_poll_interval: float = 1.0,
    ) -> None:
        self.client = client
        self.safety = safety
        self.min_order_krw = min_order_krw
        self.session_provider = session_provider
        self._clock = clock
        self._sleep = sleep
        self.fill_poll_attempts = fill_poll_attempts
        self.fill_poll_interval = fill_poll_interval
        self._orders: dict[str, OrderResult] = {}

    # ------------------------------------------------------------------ 계좌
    def account(self) -> AccountState:
        cash_payload = self.client.get("/api/v1/buying-power", params={"currency": "KRW"}, needs_account=True)
        cash = _extract_cash_buying_power(cash_payload, currency="KRW")
        holdings = self.client.get("/api/v1/holdings", needs_account=True) or {}
        views: dict[str, PositionView] = {}
        market_value = ZERO
        for item in holdings.get("items") or []:
            if str(item.get("currency", "")).upper() != "KRW":
                continue
            try:
                view = PositionView(
                    symbol=str(item["symbol"]).upper(),
                    qty=dec(item["quantity"]),
                    avg_price=dec(item["averagePurchasePrice"]),
                    last_price=dec(item["lastPrice"]) if item.get("lastPrice") else None,
                    currency="KRW",
                )
            except (KeyError, TypeError, ValueError) as exc:
                LOG.warning("토스 국내 보유 종목 파싱 실패 %s: %s", item, exc)
                continue
            views[view.symbol] = view
            market_value += view.market_value()
        return AccountState(
            cash_usd=cash,
            equity_usd=cash + market_value,
            positions=views,
            as_of=self._clock(),
            currency="KRW",
        )

    # ------------------------------------------------------------------ 주문
    def _assert_window(self, now: datetime) -> None:
        if self.session_provider is None:
            return
        try:
            window = self.session_provider(now)
        except Exception as exc:  # noqa: BLE001 - 세션 확인 실패는 주문 거부
            raise OrderRejected("session-unavailable", f"세션 확인 실패: {exc}") from exc
        if window is None:
            raise OrderRejected("order-hours-closed", "휴장일에는 주문할 수 없습니다")
        if not window.is_open(now):
            raise OrderRejected("order-hours-closed", "한국장 정규장(09:00~15:20 KST)에만 주문할 수 있습니다")

    def _build_payload(self, request: OrderRequest) -> dict[str, object]:
        if request.qty is None or request.qty <= ZERO:
            raise OrderRejected("invalid-request", "국내주식은 정수 수량 주문만 가능합니다")
        qty = int(request.qty)
        if request.qty != qty or qty <= 0:
            raise OrderRejected("invalid-request", "국내주식 주문 수량은 1주 이상 정수여야 합니다")
        if request.side == "BUY" and request.ref_price is not None:
            notional = request.ref_price * qty
            if notional < self.min_order_krw:
                raise OrderRejected(
                    "min-order-amount", f"최소 주문 금액 {int(self.min_order_krw):,}원 미만입니다"
                )
        payload: dict[str, object] = {
            "clientOrderId": request.client_order_id,
            "symbol": request.symbol.upper(),
            "side": request.side,
            "orderType": "MARKET",
            "quantity": str(qty),
            "timeInForce": "DAY",
        }
        return payload

    def place_order(self, request: OrderRequest) -> OrderResult:
        self.safety.assert_live()
        now = self._clock()
        try:
            self._assert_window(now)
            payload = self._build_payload(request)
        except OrderRejected as exc:
            LOG.warning("국내 주문 사전 검증 거부 %s: %s", exc.code, exc.message)
            return OrderResult(
                client_order_id=request.client_order_id,
                status=ORDER_STATUS_REJECTED,
                error_code=exc.code,
                message=exc.message,
                filled_at=now,
            )
        try:
            response = self._submit(payload)
        except TossApiError as exc:
            LOG.warning("토스 국내 주문 거부 %s %s: %s", request.symbol, exc.code, exc.message)
            return OrderResult(
                client_order_id=request.client_order_id,
                status=ORDER_STATUS_REJECTED,
                error_code=exc.code,
                message=exc.message,
                filled_at=now,
            )
        order_id = str((response or {}).get("orderId", ""))
        if not order_id:
            return OrderResult(
                client_order_id=request.client_order_id,
                status=ORDER_STATUS_REJECTED,
                error_code="missing-order-id",
                message="주문 응답에 orderId 가 없습니다",
                filled_at=now,
            )
        return self._sync(order_id, request.client_order_id)

    def _submit(self, payload: Mapping[str, object]) -> object:
        last_error: TossApiError | None = None
        for attempt in range(2):  # 409 request-in-progress 는 같은 키로 재시도
            try:
                return self.client.post("/api/v1/orders", json_body=payload, needs_account=True)
            except TossApiError as exc:
                if exc.code == "request-in-progress" and attempt == 0:
                    last_error = exc
                    self._sleep(self.fill_poll_interval)
                    continue
                raise
        if last_error is not None:  # pragma: no cover
            raise last_error
        raise OrderRejected("order-submit-failed", "주문 전송 실패")  # pragma: no cover

    def _sync(self, order_id: str, client_order_id: str) -> OrderResult:
        result: OrderResult | None = None
        for attempt in range(self.fill_poll_attempts):
            detail = self.client.get(f"/api/v1/orders/{order_id}", needs_account=True)
            result = TossBroker._parse_order(detail or {}, client_order_id)
            if result.status in FINAL_ORDER_STATUSES:
                return result
            if attempt + 1 < self.fill_poll_attempts:
                self._sleep(self.fill_poll_interval)
        assert result is not None
        return result

    def get_order(self, broker_order_id: str) -> OrderResult | None:
        cached = self._orders.get(broker_order_id)
        if cached is not None:
            return cached
        try:
            detail = self.client.get(f"/api/v1/orders/{broker_order_id}", needs_account=True)
        except TossApiError as exc:
            LOG.warning("국내 주문 조회 실패 %s: %s", broker_order_id, exc)
            return None
        result = TossBroker._parse_order(detail or {}, "")
        self._orders[broker_order_id] = result
        return result

    def update_prices(self, prices: Mapping[str, object]) -> None:
        return None

    def open_orders(self, symbol: str | None = None) -> list[Mapping[str, object]]:
        params: dict[str, object] = {"status": "OPEN"}
        if symbol:
            params["symbol"] = symbol.upper()
        payload = self.client.get("/api/v1/orders", params=params, needs_account=True) or {}
        orders = payload.get("orders") if isinstance(payload, Mapping) else None
        return [item for item in (orders or []) if isinstance(item, Mapping)]

    def cancel_open_orders(self, symbol: str) -> list[str]:
        """국내주식 반대 방향 미체결 409 를 막기 위해 발주 전 기존 미체결을 취소한다."""
        canceled: list[str] = []
        for item in self.open_orders(symbol):
            order_id = str(item.get("orderId") or "")
            if not order_id:
                continue
            try:
                self.client.post(f"/api/v1/orders/{order_id}/cancel", json_body={}, needs_account=True)
            except TossApiError as exc:
                LOG.warning("국내 미체결 취소 실패 %s (%s): %s", symbol, order_id, exc)
                continue
            canceled.append(order_id)
        return canceled
