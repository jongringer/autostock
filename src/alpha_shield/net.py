"""HTTP 전송 계층.

테스트는 이 `HttpTransport` 프로토콜을 가짜로 구현해 실제 네트워크 없이
토스증권·Yahoo·SEC·Nasdaq 요청 형식을 검증한다.
"""

from __future__ import annotations

import gzip
import http.client
import json
import logging
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from dataclasses import dataclass, field
from typing import Any, Mapping, Protocol

LOG = logging.getLogger(__name__)

DEFAULT_TIMEOUT = 15.0
DEFAULT_UA = "alpha-shield/3.3 (+https://github.com/jongringer/autostock)"


class TransportError(RuntimeError):
    """네트워크 자체 실패 (연결·타임아웃)."""


def _decompress_body(body: bytes, headers: Mapping[str, str]) -> bytes:
    if not body:
        return body
    encoding = ""
    for k, v in headers.items():
        if k.lower() == "content-encoding":
            encoding = str(v).lower()
            break
    if "gzip" in encoding or body[:2] == b"\x1f\x8b":
        try:
            return gzip.decompress(body)
        except OSError:
            return body
    if "deflate" in encoding:
        try:
            return zlib.decompress(body)
        except zlib.error:
            try:
                return zlib.decompress(body, -zlib.MAX_WBITS)
            except zlib.error:
                return body
    return body


@dataclass(frozen=True)
class HttpResponse:
    status: int
    headers: Mapping[str, str] = field(default_factory=dict)
    body: bytes = b""
    url: str = ""

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300

    def _decoded_body(self) -> bytes:
        return _decompress_body(self.body, self.headers)

    def json(self) -> Any:
        raw = self._decoded_body()
        if not raw:
            return None
        return json.loads(raw.decode("utf-8"))

    def text(self) -> str:
        charset = "utf-8"
        content_type = self.header("Content-Type", "") or ""
        if "charset=" in content_type:
            charset = content_type.split("charset=", 1)[1].split(";")[0].strip() or "utf-8"
        return self._decoded_body().decode(charset, errors="replace")

    def header(self, name: str, default: str | None = None) -> str | None:
        for key, value in self.headers.items():
            if key.lower() == name.lower():
                return value
        return default


class HttpTransport(Protocol):
    def request(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        params: Mapping[str, object] | None = None,
        json_body: Any | None = None,
        form: Mapping[str, str] | None = None,
        timeout: float = DEFAULT_TIMEOUT,
    ) -> HttpResponse: ...


class _IPv4HTTPSConnection(http.client.HTTPSConnection):
    """IPv4 를 우선 사용해 토스 Open API 허용 IP(IPv4) 와 일치시킨다 (IPv4 불가 시 IPv6 폴백)."""

    def connect(self) -> None:
        last_err: OSError | None = None
        try:
            infos = socket.getaddrinfo(self.host, self.port, socket.AF_INET, socket.SOCK_STREAM)
        except OSError:
            infos = []
        for af, socktype, proto, _, sa in infos:
            sock: socket.socket | None = None
            try:
                sock = socket.socket(af, socktype, proto)
                if self.timeout is not socket._GLOBAL_DEFAULT_TIMEOUT:
                    sock.settimeout(self.timeout)
                sock.connect(sa)
                self.sock = self._context.wrap_socket(sock, server_hostname=self.host)
                return
            except OSError as exc:
                last_err = exc
                if sock is not None:
                    sock.close()
        if infos and last_err is not None:
            LOG.debug("IPv4 연결 실패(%s:%s) — 기본(IPv6 포함) 폴백: %s", self.host, self.port, last_err)
        super().connect()


class _IPv4HTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self, req: urllib.request.Request):
        return self.do_open(_IPv4HTTPSConnection, req, context=self._context)


class UrllibTransport:
    """표준 라이브러리만 쓰는 실제 전송 구현 (IPv4 우선 + gzip 자동 해제)."""

    def __init__(self, user_agent: str = DEFAULT_UA, sleep=time.sleep) -> None:
        self.user_agent = user_agent
        self._sleep = sleep
        self.calls = 0
        self._opener = urllib.request.build_opener(_IPv4HTTPSHandler())

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        params: Mapping[str, object] | None = None,
        json_body: Any | None = None,
        form: Mapping[str, str] | None = None,
        timeout: float = DEFAULT_TIMEOUT,
    ) -> HttpResponse:
        if params:
            encoded = urllib.parse.urlencode(
                {key: value for key, value in params.items() if value is not None}, doseq=True
            )
            url = f"{url}{'&' if '?' in url else '?'}{encoded}"
        data: bytes | None = None
        final_headers = {"User-Agent": self.user_agent, "Accept": "application/json"}
        if json_body is not None:
            data = json.dumps(json_body).encode("utf-8")
            final_headers["Content-Type"] = "application/json"
        elif form is not None:
            data = urllib.parse.urlencode(form).encode("utf-8")
            final_headers["Content-Type"] = "application/x-www-form-urlencoded"
        if headers:
            final_headers.update({k: v for k, v in headers.items()})
        request = urllib.request.Request(url, data=data, headers=final_headers, method=method.upper())
        self.calls += 1
        try:
            with self._opener.open(request, timeout=timeout) as response:
                resp_headers = dict(response.headers.items())
                body = _decompress_body(response.read(), resp_headers)
                return HttpResponse(
                    status=response.status,
                    headers=resp_headers,
                    body=body,
                    url=url,
                )
        except urllib.error.HTTPError as exc:  # 4xx/5xx 도 응답으로 돌려준다
            resp_headers = dict(exc.headers.items()) if exc.headers else {}
            body = _decompress_body(exc.read() if exc.fp else b"", resp_headers)
            return HttpResponse(
                status=exc.code,
                headers=resp_headers,
                body=body,
                url=url,
            )
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise TransportError(f"{method} {url} 실패: {exc}") from exc


class RetryingTransport:
    """429/5xx/네트워크 오류에 지수 백오프를 적용하는 데코레이터.

    `Retry-After` 헤더가 있으면 그 값을 우선한다.
    """

    def __init__(
        self,
        inner: HttpTransport,
        max_retries: int = 3,
        base_delay: float = 1.0,
        max_delay: float = 30.0,
        sleep=time.sleep,
        logger: logging.Logger | None = None,
    ) -> None:
        self.inner = inner
        self.max_retries = max_retries
        self.base_delay = base_delay
        self.max_delay = max_delay
        self._sleep = sleep
        self.log = logger or LOG

    def request(self, method: str, url: str, **kwargs: Any) -> HttpResponse:
        attempt = 0
        while True:
            attempt += 1
            try:
                response = self.inner.request(method, url, **kwargs)
            except TransportError:
                if attempt > self.max_retries:
                    raise
                self._sleep(self._delay(attempt, None))
                continue
            if response.status == 429 or 500 <= response.status < 600:
                if attempt > self.max_retries:
                    return response
                retry_after = response.header("Retry-After")
                self._sleep(self._delay(attempt, retry_after))
                continue
            return response

    def _delay(self, attempt: int, retry_after: str | None) -> float:
        if retry_after:
            try:
                return min(self.max_delay, max(0.0, float(retry_after)))
            except ValueError:
                pass
        return min(self.max_delay, self.base_delay * (2 ** (attempt - 1)))
