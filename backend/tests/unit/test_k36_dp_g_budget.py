from __future__ import annotations

import io
import json
import socket
import socketserver
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Iterator

import pytest
from pydantic import ValidationError

from src.config.settings import Settings, settings
from src.infrastructure import cache, provider_egress, provider_guard, task_queue, tushare_client
from src.infrastructure.http_client import HttpClient, HttpClientError, HttpResponse, HttpTimeoutProfile
from src.services.data_sync import data_source_health_service
from src.services.providers import gdelt_client_service, object_storage_service

pytestmark = pytest.mark.unit


def _enable_gdelt_health_probe(monkeypatch: pytest.MonkeyPatch) -> None:
    original = provider_egress.provider_policy

    def resolve(name: str) -> provider_egress.ProviderEgressPolicy:
        policy = original(name)
        if name != "gdelt":
            return policy
        return provider_egress.ProviderEgressPolicy(
            name=policy.name,
            domains=policy.domains,
            egress=policy.egress,
            enabled=True,
        )

    monkeypatch.setattr(provider_egress, "provider_policy", resolve)


class _Limiter:
    def acquire(self) -> float:
        return 0.0


class _HttpClient:
    def __init__(self, response: HttpResponse | BaseException) -> None:
        self.response = response
        self.calls: list[dict[str, Any]] = []

    def request(self, method: str, url: str, **kwargs: Any) -> HttpResponse:
        self.calls.append({"method": method, "url": url, **kwargs})
        if isinstance(self.response, BaseException):
            raise self.response
        return self.response

    def get_bytes(self, url: str, **kwargs: Any) -> bytes:
        self.calls.append({"method": "GET", "url": url, **kwargs})
        if isinstance(self.response, BaseException):
            raise self.response
        return self.response.content


@contextmanager
def _local_http_server(
    behavior: Callable[[BaseHTTPRequestHandler], None],
) -> Iterator[str]:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self) -> None:  # noqa: N802
            behavior(self)

        def do_HEAD(self) -> None:  # noqa: N802
            behavior(self)

        def do_POST(self) -> None:  # noqa: N802
            behavior(self)

        def do_DELETE(self) -> None:  # noqa: N802
            behavior(self)

        def log_message(self, _format: str, *_args: Any) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = False
    server.block_on_close = True
    thread = threading.Thread(
        target=server.serve_forever,
        name="dp-g-local-http-server",
    )
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=1)
        assert not thread.is_alive()


def _write_trickle(
    handler: BaseHTTPRequestHandler,
    *,
    chunks: int,
    interval_seconds: float,
    closed: threading.Event | None = None,
    status_code: int = 200,
    content_type: str = "application/octet-stream",
) -> None:
    handler.send_response(status_code)
    handler.send_header("Content-Type", content_type)
    handler.send_header("Content-Length", str(chunks))
    handler.end_headers()
    try:
        for _ in range(chunks):
            handler.wfile.write(b"x")
            handler.wfile.flush()
            time.sleep(interval_seconds)
    except (BrokenPipeError, ConnectionResetError):
        if closed is not None:
            closed.set()


class _RespServerState:
    def __init__(
        self,
        *,
        mode: str = "fast",
        interval_seconds: float = 0.0,
    ) -> None:
        self.mode = mode
        self.interval_seconds = interval_seconds
        self.connections = 0
        self.commands: list[tuple[bytes, ...]] = []
        self.disconnected = threading.Event()
        self.stop = threading.Event()
        self.lock = threading.Lock()
        self.active_sockets: set[socket.socket] = set()


def _wait_for_resp_clients_to_close(
    state: _RespServerState,
    *,
    timeout_seconds: float,
) -> bool:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        with state.lock:
            if not state.active_sockets:
                return True
        time.sleep(0.005)
    with state.lock:
        return not state.active_sockets


def _read_resp_command(stream: Any) -> tuple[bytes, ...] | None:
    first = stream.readline()
    if not first:
        return None
    if not first.startswith(b"*"):
        raise AssertionError(first)
    command: list[bytes] = []
    for _ in range(int(first[1:-2])):
        length_line = stream.readline()
        if not length_line.startswith(b"$"):
            raise AssertionError(length_line)
        length = int(length_line[1:-2])
        value = stream.read(length)
        if stream.read(2) != b"\r\n":
            raise AssertionError("invalid RESP terminator")
        command.append(value)
    return tuple(command)


@contextmanager
def _local_resp_server(
    *,
    mode: str = "fast",
    interval_seconds: float = 0.0,
) -> Iterator[tuple[str, _RespServerState]]:
    state = _RespServerState(
        mode=mode,
        interval_seconds=interval_seconds,
    )

    class Server(socketserver.ThreadingTCPServer):
        allow_reuse_address = True
        daemon_threads = False
        block_on_close = True

    class Handler(socketserver.StreamRequestHandler):
        def setup(self) -> None:
            super().setup()
            with state.lock:
                state.connections += 1
                state.active_sockets.add(self.request)

        def finish(self) -> None:
            with state.lock:
                state.active_sockets.discard(self.request)
            super().finish()

        def _send(self, payload: bytes) -> bool:
            if state.mode != "trickle":
                try:
                    self.request.sendall(payload)
                    return True
                except OSError:
                    state.disconnected.set()
                    return False
            for byte in payload:
                time.sleep(state.interval_seconds)
                try:
                    self.request.sendall(bytes([byte]))
                except OSError:
                    state.disconnected.set()
                    return False
            return True

        def handle(self) -> None:
            while not state.stop.is_set():
                try:
                    command = _read_resp_command(self.rfile)
                except (ConnectionError, OSError, ValueError):
                    return
                if command is None:
                    return
                with state.lock:
                    state.commands.append(command)
                verb = command[0].upper()
                if (
                    verb == b"CLIENT"
                    and len(command) > 1
                    and command[1].upper() == b"SETINFO"
                ):
                    try:
                        self.request.sendall(
                            b"-ERR unknown command 'CLIENT SETINFO'\r\n"
                        )
                    except OSError:
                        state.disconnected.set()
                        return
                    continue
                if verb in {b"CLIENT", b"AUTH", b"SELECT"}:
                    try:
                        self.request.sendall(b"+OK\r\n")
                    except OSError:
                        state.disconnected.set()
                        return
                    continue
                if state.mode == "accept-no-response":
                    state.stop.wait(timeout=2.0)
                    return
                if state.mode == "read-interruption":
                    self.request.sendall(b"$5\r\nv")
                    return
                if verb == b"PING":
                    if not self._send(b"+PONG\r\n"):
                        return
                elif verb == b"GET":
                    if len(command) > 1 and command[1] == b"null":
                        if not self._send(b"$-1\r\n"):
                            return
                    elif not self._send(b"$5\r\nvalue\r\n"):
                        return
                elif verb == b"ZERO":
                    if not self._send(b":0\r\n"):
                        return
                else:
                    if not self._send(b"-ERR unsupported\r\n"):
                        return

    server = Server(("127.0.0.1", 0), Handler)
    thread = threading.Thread(
        target=server.serve_forever,
        name="dp-g-local-resp-server",
    )
    thread.start()
    try:
        yield f"redis://127.0.0.1:{server.server_address[1]}/0", state
    finally:
        state.stop.set()
        server.shutdown()
        with state.lock:
            active = list(state.active_sockets)
        for conn in active:
            try:
                conn.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            conn.close()
        server.server_close()
        thread.join(timeout=1)
        assert not thread.is_alive()


def _reset_tushare_local(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tushare_client, "_LOCAL_COOLDOWN_UNTIL", 0.0)
    monkeypatch.setattr(tushare_client, "_LOCAL_HALF_OPEN_OWNER", None)
    monkeypatch.setattr(tushare_client, "_record_tushare_call", lambda **_kwargs: None)


def test_locked_dependency_budget_defaults_and_validation() -> None:
    assert (
        settings.cache_redis_connect_timeout_seconds,
        settings.cache_redis_read_timeout_seconds,
        settings.cache_redis_pool_wait_timeout_seconds,
        settings.cache_redis_max_retries,
        settings.cache_redis_total_timeout_seconds,
    ) == (0.150, 0.250, 0.050, 0, 0.300)
    assert (
        settings.broker_redis_connect_timeout_seconds,
        settings.broker_redis_read_timeout_seconds,
        settings.broker_redis_pool_wait_timeout_seconds,
        settings.broker_redis_max_retries,
        settings.broker_redis_total_timeout_seconds,
    ) == (0.150, 0.500, 0.100, 0, 0.750)
    assert (
        settings.s3_control_connect_timeout_seconds,
        settings.s3_control_read_timeout_seconds,
        settings.s3_control_pool_wait_timeout_seconds,
        settings.s3_control_max_retries,
        settings.s3_control_total_timeout_seconds,
    ) == (0.200, 0.500, 0.100, 0, 0.800)
    assert (
        settings.s3_stream_connect_timeout_seconds,
        settings.s3_stream_read_idle_timeout_seconds,
        settings.s3_stream_pool_wait_timeout_seconds,
        settings.s3_stream_max_retries,
    ) == (0.200, 0.500, 0.100, 0)
    assert (
        settings.gdelt_connect_timeout_seconds,
        settings.gdelt_read_timeout_seconds,
        settings.gdelt_pool_wait_timeout_seconds,
        settings.gdelt_max_retries,
        settings.gdelt_total_timeout_seconds,
        settings.gdelt_health_total_timeout_seconds,
    ) == (0.200, 0.500, 0.100, 0, 0.750, 1.500)
    assert (
        settings.tushare_transport_connect_timeout_seconds,
        settings.tushare_transport_read_timeout_seconds,
        settings.tushare_transport_pool_wait_timeout_seconds,
        settings.tushare_transport_max_attempts,
        settings.tushare_transport_total_timeout_seconds,
    ) == (0.300, 1.500, 0.100, 2, 3.000)

    with pytest.raises(ValidationError):
        Settings(cache_redis_read_timeout_seconds=0)
    with pytest.raises(ValidationError):
        Settings(gdelt_max_retries=1)
    with pytest.raises(ValidationError):
        Settings(tushare_transport_max_attempts=3)


def test_cache_redis_uses_blocking_pool_phase_budgets() -> None:
    client = cache.new_bounded_redis_client(
        "redis://127.0.0.1:6379/15",
        budget=cache.RedisClientBudget(0.150, 0.250, 0.050, 0.300, 0),
        max_connections=3,
    )
    pool = client.connection_pool
    assert pool.timeout == 0.050
    assert pool.max_connections == 3
    assert pool.connection_kwargs["socket_connect_timeout"] == 0.150
    assert pool.connection_kwargs["socket_timeout"] == 0.250
    assert pool.connection_kwargs["retry_on_timeout"] is False
    assert pool.operation_total_timeout_seconds == 0.300
    assert pool.operation_read_timeout_seconds == 0.250
    assert client._a_stock_total_timeout_seconds == 0.300


@pytest.mark.parametrize(
    ("decode_responses", "budget", "interval_seconds", "upper_bound"),
    [
        (
            True,
            cache.RedisClientBudget(0.150, 0.250, 0.050, 0.300, 0),
            0.060,
            0.550,
        ),
        (
            False,
            cache.RedisClientBudget(0.150, 0.500, 0.100, 0.750, 0),
            0.200,
            1.100,
        ),
    ],
)
def test_redis_resp_trickle_obeys_command_total_and_discards_socket(
    decode_responses: bool,
    budget: cache.RedisClientBudget,
    interval_seconds: float,
    upper_bound: float,
) -> None:
    with _local_resp_server(
        mode="trickle",
        interval_seconds=interval_seconds,
    ) as (url, state):
        client = cache.new_bounded_redis_client(
            url,
            budget=budget,
            max_connections=1,
            decode_responses=decode_responses,
        )
        started = time.monotonic()
        with pytest.raises(Exception, match="total deadline exceeded"):
            client.ping()
        elapsed = time.monotonic() - started
        assert budget.total_timeout_seconds * 0.75 <= elapsed < upper_bound
        assert state.disconnected.wait(timeout=budget.total_timeout_seconds)
        first_connection_count = state.connections

        state.mode = "fast"
        assert client.ping() is True
        assert state.connections == first_connection_count + 1
        assert any(command[:2] == (b"CLIENT", b"SETINFO") for command in state.commands)
        client.close()


def test_redis_get_trickle_uses_same_total_deadline_as_ping() -> None:
    with _local_resp_server(
        mode="trickle",
        interval_seconds=0.040,
    ) as (url, state):
        client = cache.new_bounded_redis_client(
            url,
            budget=cache.RedisClientBudget(
                0.150,
                0.250,
                0.050,
                0.300,
                0,
            ),
            max_connections=1,
        )
        started = time.monotonic()
        with pytest.raises(Exception, match="total deadline exceeded"):
            client.get("key")
        elapsed = time.monotonic() - started
        assert 0.225 <= elapsed < 0.550
        assert state.disconnected.wait(timeout=0.300)
        client.close()


def test_redis_pool_wait_is_part_of_the_same_total_deadline() -> None:
    with _local_resp_server() as (url, _state):
        client = cache.new_bounded_redis_client(
            url,
            budget=cache.RedisClientBudget(
                0.150,
                0.250,
                1.000,
                0.200,
                0,
            ),
            max_connections=1,
        )
        pool = client.connection_pool
        held = pool.get_connection()
        started = time.monotonic()
        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(client.ping)
            with pytest.raises(Exception, match="No connection available"):
                future.result(timeout=0.500)
        elapsed = time.monotonic() - started
        pool.release(held)
        client.close()
        assert pool.timeout == 0.200
        assert 0.150 <= elapsed < 0.400


def test_redis_refused_no_response_interruption_and_value_shapes() -> None:
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    refused_port = probe.getsockname()[1]
    probe.close()
    refused = cache.new_bounded_redis_client(
        f"redis://127.0.0.1:{refused_port}/0",
        budget=cache.RedisClientBudget(0.100, 0.100, 0.050, 0.200, 0),
    )
    with pytest.raises(Exception):
        refused.ping()
    refused.close()

    for mode in ("accept-no-response", "read-interruption"):
        with _local_resp_server(mode=mode) as (url, _state):
            client = cache.new_bounded_redis_client(
                url,
                budget=cache.RedisClientBudget(
                    0.100,
                    0.100,
                    0.050,
                    0.250,
                    0,
                ),
            )
            with pytest.raises(Exception):
                client.get("key")
            client.close()

    with _local_resp_server() as (url, _state):
        text_client = cache.new_bounded_redis_client(
            url,
            budget=cache.RedisClientBudget(
                0.100,
                0.100,
                0.050,
                0.250,
                0,
            ),
        )
        binary_client = cache.new_bounded_redis_client(
            url,
            budget=cache.RedisClientBudget(
                0.100,
                0.100,
                0.050,
                0.250,
                0,
            ),
            decode_responses=False,
        )
        assert text_client.get("null") is None
        assert text_client.execute_command("ZERO") == 0
        assert text_client.get("value") == "value"
        assert binary_client.get("value") == b"value"
        text_client.close()
        binary_client.close()


def test_cache_fifty_resp_blackholes_release_within_twice_budget() -> None:
    with _local_resp_server(
        mode="trickle",
        interval_seconds=0.060,
    ) as (url, state):
        client = cache.new_bounded_redis_client(
            url,
            budget=cache.RedisClientBudget(
                0.150,
                0.250,
                0.050,
                0.300,
                0,
            ),
            max_connections=50,
        )
        started = time.monotonic()
        with ThreadPoolExecutor(max_workers=50) as executor:
            futures = [executor.submit(client.ping) for _ in range(50)]
            for future in futures:
                with pytest.raises(Exception):
                    future.result(timeout=0.600)
        elapsed = time.monotonic() - started
        assert elapsed < 0.600
        assert all(future.done() for future in futures)
        assert client.connection_pool.pool.qsize() == 50
        assert state.disconnected.wait(timeout=0.300)
        assert _wait_for_resp_clients_to_close(
            state,
            timeout_seconds=0.300,
        )
        client.close()


def test_broker_concurrent_resp_blackholes_leave_no_client_work() -> None:
    with _local_resp_server(
        mode="trickle",
        interval_seconds=0.200,
    ) as (url, state):
        client = cache.new_bounded_redis_client(
            url,
            budget=cache.RedisClientBudget(
                0.150,
                0.500,
                0.100,
                0.750,
                0,
            ),
            max_connections=8,
            decode_responses=False,
        )
        started = time.monotonic()
        with ThreadPoolExecutor(max_workers=8) as executor:
            futures = [executor.submit(client.ping) for _ in range(8)]
            for future in futures:
                with pytest.raises(Exception):
                    future.result(timeout=1.500)
        elapsed = time.monotonic() - started
        assert elapsed < 1.500
        assert all(future.done() for future in futures)
        assert client.connection_pool.pool.qsize() == 8
        assert state.disconnected.wait(timeout=0.750)
        assert _wait_for_resp_clients_to_close(
            state,
            timeout_seconds=0.750,
        )
        client.close()


def test_cache_failure_opens_fail_open_circuit_without_cross_key_value(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Redis:
        def get(self, key: str) -> str:
            if key == "tenant-a":
                raise TimeoutError("redis://:secret@internal/cache")
            return '{"tenant":"b"}'

    monkeypatch.setattr(cache, "_REDIS_CLIENT", Redis())
    monkeypatch.setattr(cache, "_REDIS_UNAVAILABLE_UNTIL", 0.0)
    first = cache.get_json("tenant-a")
    second = cache.get_json("tenant-b")
    assert first == cache.CacheRead(hit=False, error="redis unavailable")
    assert second == cache.CacheRead(hit=False, error="redis unavailable")
    assert "secret" not in str(first)


def test_cache_blackhole_initialization_converges_without_connection_burst(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entered = threading.Event()
    calls = 0

    def blackhole() -> object:
        nonlocal calls
        calls += 1
        entered.set()
        time.sleep(settings.cache_redis_total_timeout_seconds)
        raise TimeoutError("read timeout")

    monkeypatch.setattr(cache, "_REDIS_CLIENT", None)
    monkeypatch.setattr(cache, "_REDIS_UNAVAILABLE_UNTIL", 0.0)
    monkeypatch.setattr(cache, "_new_redis_client", blackhole)
    started = time.monotonic()
    with ThreadPoolExecutor(max_workers=50) as pool:
        futures = [pool.submit(cache._redis_client) for _ in range(50)]
        assert entered.wait(timeout=0.300)
        assert [future.result(timeout=0.600) for future in futures] == [None] * 50
    assert time.monotonic() - started < 0.600
    assert calls == 1
    assert all(future.done() for future in futures)


def test_broker_uses_independent_bounded_client(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}
    fake_client = object()
    fake_broker = object()
    monkeypatch.setattr(task_queue, "_BROKER_CONFIGURED", False)
    monkeypatch.setattr(
        task_queue,
        "new_bounded_redis_client",
        lambda url, *, budget, decode_responses: captured.update(
            url=url,
            budget=budget,
            decode_responses=decode_responses,
        )
        or fake_client,
    )
    import dramatiq
    from dramatiq.brokers import redis as redis_broker_module

    monkeypatch.setattr(redis_broker_module, "RedisBroker", lambda *, client: captured.update(client=client) or fake_broker)
    monkeypatch.setattr(dramatiq, "set_broker", lambda broker: captured.update(broker=broker))
    monkeypatch.setattr(dramatiq, "get_broker", lambda: fake_broker)

    assert task_queue.configure_dramatiq_broker() is fake_broker
    assert captured["client"] is fake_client
    assert captured["url"] == settings.dramatiq_broker_url
    assert captured["decode_responses"] is False
    assert captured["budget"] == cache.RedisClientBudget(0.150, 0.500, 0.100, 0.750, 0)


def test_http_outer_total_deadline_prevents_a_second_transport_attempt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = {"value": 100.0}
    calls = 0
    client = HttpClient(max_retries=2, backoff_seconds=0)

    def accept_without_response(*_args: Any, **_kwargs: Any) -> HttpResponse:
        nonlocal calls
        calls += 1
        now["value"] += 0.301
        raise HttpClientError("read timeout")

    monkeypatch.setattr("src.infrastructure.http_client.time.monotonic", lambda: now["value"])
    monkeypatch.setattr(client, "_request_once", accept_without_response)
    with pytest.raises(HttpClientError, match="total deadline exceeded"):
        client.request(
            "GET",
            "https://blackhole.invalid",
            retries=2,
            timeout_profile=HttpTimeoutProfile(0.150, 0.250, 0.050, 0.300),
        )
    client.close()
    assert calls == 1


def test_http_real_slow_trickle_obeys_total_deadline_and_closes_socket() -> None:
    closed = threading.Event()

    def behavior(handler: BaseHTTPRequestHandler) -> None:
        _write_trickle(
            handler,
            chunks=100,
            interval_seconds=0.020,
            closed=closed,
        )

    with _local_http_server(behavior) as base_url:
        client = HttpClient(max_retries=0)
        started = time.monotonic()
        with pytest.raises(HttpClientError, match="total deadline exceeded"):
            client.request(
                "GET",
                f"{base_url}/slow-body",
                retries=0,
                timeout_profile=HttpTimeoutProfile(0.100, 0.100, 0.050, 0.200),
            )
        elapsed = time.monotonic() - started
        client.close()
        assert 0.150 <= elapsed < 0.400
        assert closed.wait(timeout=0.400)


@pytest.mark.parametrize("mode", ["accept-no-response", "slow-headers"])
def test_http_headers_and_no_response_share_the_hard_total_deadline(mode: str) -> None:
    client_gone = threading.Event()

    def behavior(handler: BaseHTTPRequestHandler) -> None:
        time.sleep(0.350)
        if mode == "accept-no-response":
            try:
                handler.connection.sendall(b"")
            except OSError:
                client_gone.set()
            return
        try:
            handler.send_response(200)
            handler.send_header("Content-Length", "0")
            handler.end_headers()
        except (BrokenPipeError, ConnectionResetError):
            client_gone.set()

    with _local_http_server(behavior) as base_url:
        client = HttpClient(max_retries=0)
        started = time.monotonic()
        with pytest.raises(HttpClientError, match="total deadline exceeded"):
            client.request(
                "GET",
                f"{base_url}/{mode}",
                retries=0,
                timeout_profile=HttpTimeoutProfile(0.100, 0.300, 0.050, 0.150),
            )
        elapsed = time.monotonic() - started
        client.close()
        assert 0.100 <= elapsed < 0.300


def test_http_retry_and_backoff_cannot_escape_total_budget() -> None:
    requests = 0

    def behavior(handler: BaseHTTPRequestHandler) -> None:
        nonlocal requests
        requests += 1
        handler.send_response(503)
        handler.send_header("Content-Length", "0")
        handler.end_headers()

    with _local_http_server(behavior) as base_url:
        client = HttpClient(max_retries=2, backoff_seconds=0.200)
        started = time.monotonic()
        with pytest.raises(HttpClientError, match="total deadline exceeded"):
            client.request(
                "GET",
                f"{base_url}/retry",
                retries=2,
                timeout_profile=HttpTimeoutProfile(0.100, 0.100, 0.050, 0.150),
            )
        elapsed = time.monotonic() - started
        client.close()
    assert 0.100 <= elapsed < 0.300
    assert requests == 1


def test_s3_clients_use_locked_profiles_and_zero_sdk_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: list[dict[str, Any]] = []

    def fake_client(_service: str, **kwargs: Any) -> object:
        captured.append(kwargs)
        return object()

    import boto3

    monkeypatch.setattr(boto3, "client", fake_client)
    object_storage_service._s3_client.cache_clear()
    common = dict(endpoint_url="http://minio.test", region_name="r", access_key="a", secret_key="s")
    object_storage_service._s3_client(**common, streaming=False)
    object_storage_service._s3_client(**common, streaming=True)
    control = captured[0]["config"]
    stream = captured[1]["config"]
    assert (control.connect_timeout, control.read_timeout, control.max_pool_connections) == (0.2, 0.5, 8)
    assert control.retries["total_max_attempts"] == 1
    assert (stream.connect_timeout, stream.read_timeout, stream.max_pool_connections) == (0.2, 0.5, 8)
    assert stream.retries["total_max_attempts"] == 1
    object_storage_service._s3_client.cache_clear()


def test_s3_production_store_routes_control_and_stream_methods_without_nested_slots(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    trace: list[tuple[str, str]] = []
    metadata: dict[str, str] = {}
    completed = False

    class Missing(RuntimeError):
        response = {
            "Error": {"Code": "NoSuchKey"},
            "ResponseMetadata": {"HTTPStatusCode": 404},
        }

    class ControlClient:
        def head_object(self, **_kwargs: Any) -> dict[str, Any]:
            trace.append(("control", "head_object"))
            if not completed:
                raise Missing
            return {
                "ContentLength": 7,
                "Metadata": dict(metadata),
            }

        def create_multipart_upload(self, **kwargs: Any) -> dict[str, str]:
            trace.append(("control", "create_multipart_upload"))
            metadata.update(kwargs["Metadata"])
            return {"UploadId": "upload-1"}

        def complete_multipart_upload(self, **_kwargs: Any) -> dict[str, str]:
            nonlocal completed
            trace.append(("control", "complete_multipart_upload"))
            completed = True
            return {"ETag": '"done"'}

        def abort_multipart_upload(self, **_kwargs: Any) -> None:
            trace.append(("control", "abort_multipart_upload"))

    class StreamClient:
        def upload_part(self, **kwargs: Any) -> dict[str, str]:
            trace.append(("stream", "upload_part"))
            assert kwargs["Body"] == b"payload"
            return {"ETag": '"part-1"'}

        def get_object(self, **_kwargs: Any) -> dict[str, Any]:
            trace.append(("stream", "get_object"))
            raise AssertionError("metadata winner must not stream")

    control = ControlClient()
    stream = StreamClient()
    slot_calls = 0
    released = 0

    def acquire(*, streaming: bool) -> Callable[[], None]:
        nonlocal slot_calls
        assert streaming is True
        slot_calls += 1

        def release() -> None:
            nonlocal released
            released += 1

        return release

    monkeypatch.setattr(object_storage_service, "_acquire_s3_operation_slot", acquire)
    monkeypatch.setattr(
        object_storage_service,
        "_s3_client",
        lambda **kwargs: stream if kwargs["streaming"] else control,
    )
    monkeypatch.setattr(object_storage_service.settings, "object_storage_bucket", "bucket")

    result = object_storage_service._store_s3(
        b"payload",
        "object-key",
        "application/octet-stream",
        content_hash=object_storage_service.sha256_bytes(b"payload"),
    )

    assert result == "s3://bucket/object-key"
    assert trace == [
        ("control", "head_object"),
        ("control", "create_multipart_upload"),
        ("stream", "upload_part"),
        ("control", "complete_multipart_upload"),
        ("control", "head_object"),
    ]
    assert slot_calls == released == 1


def test_s3_upload_failure_uses_stream_for_data_and_control_for_abort(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    trace: list[tuple[str, str]] = []

    class Missing(RuntimeError):
        response = {
            "Error": {"Code": "NoSuchKey"},
            "ResponseMetadata": {"HTTPStatusCode": 404},
        }

    class ControlClient:
        def head_object(self, **_kwargs: Any) -> dict[str, Any]:
            trace.append(("control", "head_object"))
            raise Missing

        def create_multipart_upload(self, **_kwargs: Any) -> dict[str, str]:
            trace.append(("control", "create_multipart_upload"))
            return {"UploadId": "upload-1"}

        def abort_multipart_upload(self, **_kwargs: Any) -> None:
            trace.append(("control", "abort_multipart_upload"))

    class StreamClient:
        def upload_part(self, **_kwargs: Any) -> dict[str, str]:
            trace.append(("stream", "upload_part"))
            raise RuntimeError("stream interrupted")

    monkeypatch.setattr(object_storage_service.settings, "object_storage_bucket", "bucket")
    with pytest.raises(RuntimeError, match="stream interrupted"):
        object_storage_service._store_s3_stream(
            ControlClient(),
            StreamClient(),
            io.BytesIO(b"payload"),
            "object-key",
            None,
            expected_hash=object_storage_service.sha256_bytes(b"payload"),
            expected_size=7,
        )
    assert trace == [
        ("control", "head_object"),
        ("control", "create_multipart_upload"),
        ("stream", "upload_part"),
        ("control", "abort_multipart_upload"),
    ]


def test_s3_control_client_consumes_real_total_deadline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def behavior(_handler: BaseHTTPRequestHandler) -> None:
        time.sleep(0.400)

    with _local_http_server(behavior) as endpoint:
        http_client = HttpClient(max_retries=0)
        monkeypatch.setattr(
            object_storage_service,
            "get_shared_http_client",
            lambda: http_client,
        )
        monkeypatch.setattr(
            object_storage_service.settings,
            "s3_control_total_timeout_seconds",
            0.180,
        )
        object_storage_service._s3_client.cache_clear()
        control = object_storage_service._s3_client(
            endpoint_url=endpoint,
            region_name="us-east-1",
            access_key="access",
            secret_key="secret",
            streaming=False,
        )
        started = time.monotonic()
        with pytest.raises(
            object_storage_service._S3ControlError,
            match="S3 control request failed",
        ):
            control.head_object(Bucket="bucket", Key="key")
        elapsed = time.monotonic() - started
        http_client.close()
        object_storage_service._s3_client.cache_clear()
        assert 0.130 <= elapsed < 0.360


def test_s3_control_client_signs_and_parses_all_control_methods(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    trace: list[tuple[str, str]] = []

    def behavior(handler: BaseHTTPRequestHandler) -> None:
        trace.append((handler.command, handler.path))
        assert handler.headers.get("Authorization", "").startswith("AWS4-HMAC-SHA256 ")
        content_length = int(handler.headers.get("Content-Length") or 0)
        if content_length:
            handler.rfile.read(content_length)
        if handler.command == "HEAD":
            handler.send_response(200)
            handler.send_header("Content-Length", "7")
            handler.send_header("x-amz-meta-content-sha256", "hash")
            handler.send_header("x-amz-meta-content-size", "7")
            handler.end_headers()
            return
        if handler.command == "POST" and handler.path.endswith("?uploads"):
            payload = b"<InitiateMultipartUploadResult><UploadId>upload-1</UploadId></InitiateMultipartUploadResult>"
            handler.send_response(200)
            handler.send_header("Content-Length", str(len(payload)))
            handler.end_headers()
            handler.wfile.write(payload)
            return
        if handler.command == "POST" and "?uploadId=upload-1" in handler.path:
            payload = b"<CompleteMultipartUploadResult><ETag>etag-1</ETag></CompleteMultipartUploadResult>"
            handler.send_response(200)
            handler.send_header("Content-Length", str(len(payload)))
            handler.end_headers()
            handler.wfile.write(payload)
            return
        if handler.command == "DELETE":
            handler.send_response(204)
            handler.send_header("Content-Length", "0")
            handler.end_headers()
            return
        raise AssertionError((handler.command, handler.path))

    with _local_http_server(behavior) as endpoint:
        http_client = HttpClient(max_retries=0)
        monkeypatch.setattr(
            object_storage_service,
            "get_shared_http_client",
            lambda: http_client,
        )
        object_storage_service._s3_client.cache_clear()
        control = object_storage_service._s3_client(
            endpoint_url=endpoint,
            region_name="us-east-1",
            access_key="access",
            secret_key="secret",
            streaming=False,
        )
        head = control.head_object(Bucket="bucket", Key="key")
        created = control.create_multipart_upload(
            Bucket="bucket",
            Key="key",
            Metadata={"content-sha256": "hash", "content-size": "7"},
        )
        completed = control.complete_multipart_upload(
            Bucket="bucket",
            Key="key",
            UploadId=created["UploadId"],
            MultipartUpload={"Parts": [{"ETag": "part-1", "PartNumber": 1}]},
            IfNoneMatch="*",
        )
        control.abort_multipart_upload(
            Bucket="bucket",
            Key="key",
            UploadId=created["UploadId"],
        )
        http_client.close()
        object_storage_service._s3_client.cache_clear()

    assert head["ContentLength"] == "7"
    assert head["Metadata"] == {
        "content-sha256": "hash",
        "content-size": "7",
    }
    assert created == {"UploadId": "upload-1"}
    assert completed == {"ETag": "etag-1"}
    assert [method for method, _path in trace] == ["HEAD", "POST", "POST", "DELETE"]


def test_s3_ninth_operation_fails_fast_and_releases_slots() -> None:
    releases = [
        object_storage_service._acquire_s3_operation_slot(streaming=True)
        for _ in range(settings.s3_max_active_operations)
    ]
    try:
        with pytest.raises(object_storage_service.ObjectStorageOverloaded):
            object_storage_service._acquire_s3_operation_slot(streaming=True)
    finally:
        for release in releases:
            release()
    release = object_storage_service._acquire_s3_operation_slot(streaming=True)
    release()
    release()


def test_gdelt_profile_zero_retry_and_transport_failure_opens_circuit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    permit = provider_guard.ProviderCircuitPermit("gdelt", "business", allowed=True, owner="owner", half_open=True)
    opened: list[dict[str, Any]] = []
    http = _HttpClient(HttpClientError("blackhole"))
    monkeypatch.setattr(gdelt_client_service, "acquire_provider_circuit", lambda *_args, **_kwargs: permit)
    monkeypatch.setattr(gdelt_client_service, "get_shared_http_client", lambda: http)
    monkeypatch.setattr(
        gdelt_client_service,
        "open_provider_circuit",
        lambda value, **kwargs: opened.append({"permit": value, **kwargs}) or True,
    )

    with pytest.raises(HttpClientError, match="GDELT unavailable"):
        gdelt_client_service._gdelt_get_bytes("https://gdelt.test", scope="business")

    call = http.calls[0]
    profile = call["timeout_profile"]
    assert call["retries"] == 0
    assert (profile.connect_seconds, profile.read_seconds, profile.pool_seconds, profile.total_seconds) == (
        0.2,
        0.5,
        0.1,
        0.75,
    )
    assert opened == [{"permit": permit, "cooldown_seconds": 30, "reason": "transport_failure"}]


def test_gdelt_business_and_whole_health_have_real_wall_deadlines(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _enable_gdelt_health_probe(monkeypatch)
    closed = threading.Event()

    def behavior(handler: BaseHTTPRequestHandler) -> None:
        _write_trickle(
            handler,
            chunks=100,
            interval_seconds=0.020,
            closed=closed,
            content_type="application/json",
        )

    permit = provider_guard.ProviderCircuitPermit(
        "gdelt",
        "health",
        allowed=True,
        owner="owner",
        half_open=True,
    )
    with _local_http_server(behavior) as base_url:
        http_client = HttpClient(max_retries=0)
        monkeypatch.setattr(gdelt_client_service.settings, "gdelt_total_timeout_seconds", 0.200)
        monkeypatch.setattr(
            data_source_health_service.settings,
            "gdelt_health_total_timeout_seconds",
            0.400,
        )
        monkeypatch.setattr(
            gdelt_client_service,
            "acquire_provider_circuit",
            lambda *_args, **_kwargs: permit,
        )
        monkeypatch.setattr(
            gdelt_client_service,
            "open_provider_circuit",
            lambda *_args, **_kwargs: True,
        )
        monkeypatch.setattr(gdelt_client_service, "get_shared_http_client", lambda: http_client)

        business_started = time.monotonic()
        with pytest.raises(HttpClientError, match="GDELT unavailable"):
            gdelt_client_service._gdelt_get_bytes(
                f"{base_url}/business",
                scope="health",
            )
        business_elapsed = time.monotonic() - business_started

        monkeypatch.setattr(
            gdelt_client_service,
            "fetch_gdelt_health_sample",
            lambda: gdelt_client_service._gdelt_get_json(
                f"{base_url}/health",
                scope="health",
            ),
        )
        health_started = time.monotonic()
        health = data_source_health_service._ping_gdelt()
        health_elapsed = time.monotonic() - health_started
        http_client.close()

    assert business_elapsed < 0.400
    assert health_elapsed < 0.400
    assert health["status"] == "FAIL"
    assert health["error_message"] == "GDELT unavailable"
    assert closed.wait(timeout=0.400)


def test_circuit_half_open_owner_is_token_fenced_and_stale_owner_cannot_close(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Redis:
        def __init__(self) -> None:
            self.values: dict[str, str] = {}

        def get(self, key: str) -> str | None:
            return self.values.get(key)

        def set(self, key: str, value: str, *, nx: bool, ex: int) -> bool:
            del ex
            if nx and key in self.values:
                return False
            self.values[key] = value
            return True

        def setex(self, key: str, _ttl: int, value: str) -> bool:
            self.values[key] = value
            return True

        def ttl(self, key: str) -> int:
            return 2 if key in self.values else -2

        def eval(self, _script: str, numkeys: int, *args: Any) -> int:
            keys = args[:numkeys]
            argv = args[numkeys:]
            state_key, lock_key = keys
            owner = str(argv[0])
            if self.values.get(lock_key) != owner:
                return 0
            if len(argv) == 3:
                self.values[state_key] = str(argv[2])
            else:
                self.values.pop(state_key, None)
            self.values.pop(lock_key, None)
            return 1

    fake = Redis()
    now = {"value": 100.0}
    monkeypatch.setattr(provider_guard, "_redis_client", lambda: fake)
    monkeypatch.setattr(provider_guard.time, "time", lambda: now["value"])
    closed = provider_guard.ProviderCircuitPermit("gdelt", "health", allowed=True)
    assert provider_guard.open_provider_circuit(closed, cooldown_seconds=30, reason="timeout")
    denied = provider_guard.acquire_provider_circuit("gdelt", "health", half_open_lock_seconds=2)
    assert denied.allowed is False and denied.retry_after == 30

    now["value"] = 131.0
    first = provider_guard.acquire_provider_circuit(
        "gdelt",
        "health",
        half_open_lock_seconds=2,
        owner="first",
    )
    assert first.allowed and first.half_open
    fake.values.pop(provider_guard._circuit_half_open_key("gdelt", "health"))
    second = provider_guard.acquire_provider_circuit(
        "gdelt",
        "health",
        half_open_lock_seconds=2,
        owner="second",
    )
    assert second.allowed and second.half_open
    assert provider_guard.close_provider_circuit(first) is False
    assert provider_guard.close_provider_circuit(second) is True


def test_gdelt_health_failure_is_safe_and_other_results_survive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _enable_gdelt_health_probe(monkeypatch)
    monkeypatch.setattr(
        gdelt_client_service,
        "fetch_gdelt_health_sample",
        lambda: (_ for _ in ()).throw(HttpClientError("redis://:secret@host/private")),
    )
    monkeypatch.setattr(
        data_source_health_service,
        "SOURCES",
        [
            {
                "key": "healthy",
                "label": "Healthy",
                "category": "news",
                "endpoint": "ok",
                "ping": lambda: {"status": "OK", "sample_size": 1},
            },
            {
                "key": "gdelt",
                "label": "GDELT",
                "category": "news",
                "endpoint": "gdelt",
                "ping": data_source_health_service._ping_gdelt,
            },
        ],
    )
    monkeypatch.setattr(data_source_health_service, "_upsert", lambda *_args, **_kwargs: None)

    out = data_source_health_service.run_health_check()

    assert [row["status"] for row in out["results"]] == ["OK", "FAIL"]
    assert out["results"][1]["error_message"] == "GDELT unavailable"
    assert "secret" not in json.dumps(out, ensure_ascii=False)


def test_gdelt_whole_health_deadline_is_safe(monkeypatch: pytest.MonkeyPatch) -> None:
    _enable_gdelt_health_probe(monkeypatch)
    clock = iter((10.0, 11.502))
    monkeypatch.setattr(data_source_health_service.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(
        gdelt_client_service,
        "fetch_gdelt_health_sample",
        lambda: {"articles": [{"url": "https://example.test"}]},
    )

    out = data_source_health_service._ping_gdelt()

    assert out == {
        "status": "FAIL",
        "latency_ms": 1502,
        "error_message": "GDELT health deadline exceeded",
    }


def test_tushare_cooldown_hundred_callers_fast_fail_without_transport(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _reset_tushare_local(monkeypatch)
    calls = {"transport": 0}
    monkeypatch.setattr(
        tushare_client,
        "get_provider_cooldown",
        lambda *_args: {"reason": "cooling", "remaining_ttl_seconds": 2},
    )
    monkeypatch.setattr(
        tushare_client,
        "get_shared_http_client",
        lambda: calls.__setitem__("transport", calls["transport"] + 1),
    )
    client = tushare_client.TushareClient(token="t", api_url="https://t.test", rate_limiter=_Limiter())

    def call() -> float:
        with pytest.raises(tushare_client.TushareCooldownError) as exc_info:
            client._call_api("daily")
        return float(exc_info.value.retry_after or 0)

    with ThreadPoolExecutor(max_workers=20) as pool:
        retries = list(pool.map(lambda _idx: call(), range(100)))
    assert calls["transport"] == 0
    assert all(value > 0 for value in retries)

    with pytest.raises(tushare_client.TushareCooldownError) as exc_info:
        client._call_api("daily")
    assert "cooling" not in str(exc_info.value)
    assert "retry_after=" in str(exc_info.value)


def test_tushare_redis_failure_allows_one_local_probe_and_no_burst(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _reset_tushare_local(monkeypatch)
    entered = threading.Event()
    release = threading.Event()
    transport_calls = 0
    transport_lock = threading.Lock()

    class BlockingHttp:
        def request(self, *_args: Any, **_kwargs: Any) -> HttpResponse:
            nonlocal transport_calls
            with transport_lock:
                transport_calls += 1
            entered.set()
            release.wait(timeout=1)
            return HttpResponse(
                200,
                {},
                b'{"code":0,"data":{"fields":["ts_code"],"items":[["000001.SZ"]]}}',
            )

    monkeypatch.setattr(tushare_client, "get_provider_cooldown", lambda *_args: None)
    monkeypatch.setattr(tushare_client, "provider_guard_redis_available", lambda: False)
    monkeypatch.setattr(tushare_client, "get_shared_http_client", lambda: BlockingHttp())
    client = tushare_client.TushareClient(token="t", api_url="https://t.test", rate_limiter=_Limiter())

    outcomes: list[str] = []
    start = threading.Barrier(20)
    outcome_lock = threading.Lock()

    def call() -> None:
        start.wait()
        try:
            client._call_api("daily")
            outcome = "success"
        except tushare_client.TushareCooldownError:
            outcome = "cooldown"
        with outcome_lock:
            outcomes.append(outcome)

    with ThreadPoolExecutor(max_workers=20) as pool:
        futures = [pool.submit(call) for _ in range(20)]
        assert entered.wait(timeout=1)
        deadline = time.monotonic() + 1
        while time.monotonic() < deadline:
            with outcome_lock:
                if outcomes.count("cooldown") == 19:
                    break
            time.sleep(0.001)
        release.set()
        for future in futures:
            future.result()
    assert transport_calls == 1
    assert outcomes.count("success") == 1
    assert outcomes.count("cooldown") == 19


def test_tushare_non_cooldown_transport_is_bounded_to_two_attempts_without_sleep(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _reset_tushare_local(monkeypatch)
    http = _HttpClient(HttpClientError("read interrupted"))
    sleeps: list[float] = []
    monkeypatch.setattr(tushare_client, "get_provider_cooldown", lambda *_args: None)
    monkeypatch.setattr(tushare_client, "provider_guard_redis_available", lambda: False)
    monkeypatch.setattr(tushare_client, "get_shared_http_client", lambda: http)
    monkeypatch.setattr(tushare_client.time, "sleep", lambda seconds: sleeps.append(float(seconds)))
    client = tushare_client.TushareClient(token="t", api_url="https://t.test", rate_limiter=_Limiter())

    with pytest.raises(tushare_client.TushareClientError, match="transport unavailable"):
        client._call_api("daily", max_retries=99)

    assert len(http.calls) == 2
    assert all(call["retries"] == 0 for call in http.calls)
    assert sleeps == []
    assert tushare_client._local_cooldown_retry_after() > 0


def test_tushare_two_real_transport_attempts_share_one_total_deadline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _reset_tushare_local(monkeypatch)
    requests = 0
    closed = threading.Event()

    def behavior(handler: BaseHTTPRequestHandler) -> None:
        nonlocal requests
        requests += 1
        content_length = int(handler.headers.get("Content-Length") or 0)
        if content_length:
            handler.rfile.read(content_length)
        if requests == 1:
            handler.send_response(503)
            handler.send_header("Content-Length", "0")
            handler.end_headers()
            return
        _write_trickle(
            handler,
            chunks=100,
            interval_seconds=0.020,
            closed=closed,
            content_type="application/json",
        )

    with _local_http_server(behavior) as base_url:
        http_client = HttpClient(max_retries=0)
        monkeypatch.setattr(tushare_client.settings, "tushare_transport_total_timeout_seconds", 0.300)
        monkeypatch.setattr(tushare_client, "get_provider_cooldown", lambda *_args: None)
        monkeypatch.setattr(tushare_client, "provider_guard_redis_available", lambda: False)
        monkeypatch.setattr(tushare_client, "get_shared_http_client", lambda: http_client)
        client = tushare_client.TushareClient(
            token="token",
            api_url=f"{base_url}/tushare",
            rate_limiter=_Limiter(),
        )
        started = time.monotonic()
        with pytest.raises(tushare_client.TushareClientError):
            client._call_api("daily", max_retries=2)
        elapsed = time.monotonic() - started
        http_client.close()

    assert requests == 2
    assert 0.200 <= elapsed < 0.600
    assert closed.wait(timeout=0.600)


def test_static_guards_no_legacy_blackhole_defaults() -> None:
    root = Path(__file__).resolve().parents[2]
    tushare = (root / "src/infrastructure/tushare_client.py").read_text(encoding="utf-8")
    gdelt = (root / "src/services/providers/gdelt_client_service.py").read_text(encoding="utf-8")
    s3 = (root / "src/services/providers/object_storage_service.py").read_text(encoding="utf-8")
    assert "request.urlopen" not in tushare
    assert "_cooldown_backoff_seconds" not in tushare
    assert "timeout=20" not in gdelt
    assert "max_pool_connections=64" not in s3
    assert 'retries={"max_attempts": 3' not in s3
