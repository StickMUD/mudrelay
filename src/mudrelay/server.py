"""The relay: WebSocket clients in, one fixed game port out, bytes copied unchanged."""

from __future__ import annotations

import asyncio
import http
import ipaddress
import logging
import os
import signal
import socket
import time
import traceback
from collections.abc import Callable, Sequence

from websockets.asyncio.server import Server, ServerConnection, serve
from websockets.exceptions import ConnectionClosed
from websockets.http11 import Request, Response
from websockets.typing import Subprotocol

from . import address, config, handoff
from .config import Settings

CHUNK = 65536
GAME_CONNECT_TIMEOUT = 5

# The library's own log lines can carry request paths and frame contents, and
# the stream carries passwords, so they go nowhere whatever logging is set up.
_library_log = logging.getLogger("websockets")
_library_log.addHandler(logging.NullHandler())
_library_log.propagate = False

# All three mean "the full telnet stream in binary frames"
# (https://mudstandards.org/websocket/), in the relay's order of preference.
KNOWN_SUBPROTOCOLS = ("telnet.mudstandards.org", "telnet", "binary")


def _print(line: str) -> None:
    print(line, flush=True)


class _LibraryErrors(logging.Handler):
    """Reports the library's errors by their fixed message and exception class.

    Never the formatted message or the exception's text: either can carry
    request data. The frame where the exception was raised is a code location.
    """

    def __init__(self, log: Callable[[str], None]):
        super().__init__(logging.ERROR)
        self._log = log

    def emit(self, record: logging.LogRecord) -> None:
        detail = ""
        exc = record.exc_info[1] if record.exc_info else None
        if exc is not None:
            where = traceback.extract_tb(exc.__traceback__)[-1:]
            at = "".join(f" at {os.path.basename(f.filename)}:{f.lineno}" for f in where)
            detail = f" ({type(exc).__name__}{at})"
        self._log(f"[relay] library error: {record.msg}{detail}")


def _quote(value: str) -> str:
    """A request-derived value as it may be logged: a repr, cut short."""
    return repr(value[:200])[:210]


def select_subprotocol(
    connection: ServerConnection, offered: Sequence[Subprotocol]
) -> Subprotocol | None:
    """The first known name the client offered, in the relay's order, or None.

    A client that offers no name, or only names the relay does not know, is
    still accepted with none selected: every case gets the same framing.
    """
    for name in KNOWN_SUBPROTOCOLS:
        if name in offered:
            return Subprotocol(name)
    return None


class CannotListen(Exception):
    """RELAY_BIND could not be listened on; the message is the reason."""


class Relay:
    def __init__(self, settings: Settings, log: Callable[[str], None] = _print):
        self.settings = settings
        self.log = log
        self._server: Server | None = None
        self._clients: set[ServerConnection] = set()
        self._closing = False
        self._next_id = 0
        self._slots = 0
        self._per_address: dict[str, int] = {}

    async def start(self) -> None:
        s = self.settings
        # Not from getLogger: each relay needs its own handler writing to its own log.
        library_log = logging.Logger("websockets.relay", logging.ERROR)  # noqa: LOG001
        library_log.addHandler(_LibraryErrors(self.log))
        try:
            self._server = await self._listen(library_log)
        except OSError as exc:
            # For an address literal the system's reason is enough. For a name,
            # asyncio's own text says which of its addresses failed; for a name
            # that does not resolve, the errno is the resolver's, not the system's.
            try:
                ipaddress.ip_address(s.bind_host)
                literal = not isinstance(exc, socket.gaierror)
            except ValueError:
                literal = False
            reason = os.strerror(exc.errno) if literal and exc.errno else exc.strerror or str(exc)
            raise CannotListen(reason) from exc
        host = f"[{s.bind_host}]" if ":" in s.bind_host else s.bind_host
        self.log(f"[relay] listening on {host}:{self.port}")
        for warning in config.warnings(s):
            self.log(f"[relay] WARNING: {warning}")

    async def _listen(self, library_log: logging.Logger) -> Server:
        s = self.settings
        return await serve(
            self._handler,
            s.bind_host,
            s.bind_port,
            process_request=self._process_request,
            select_subprotocol=select_subprotocol,
            compression="deflate" if s.compression else None,
            ping_interval=s.ping_interval,
            ping_timeout=s.ping_timeout,
            # A peer that does not answer a close within the ping timeout is as
            # unresponsive as one that misses a ping; the library default is 10 s.
            close_timeout=s.ping_timeout,
            max_size=s.max_message_bytes,
            logger=library_log,
        )

    @property
    def port(self) -> int:
        return self._server.sockets[0].getsockname()[1]

    @property
    def active(self) -> int:
        return len(self._clients)

    async def close(self) -> None:
        self._closing = True
        self._server.close()
        try:
            async with asyncio.timeout(self.settings.ping_timeout):
                await self._server.wait_closed()
        except TimeoutError:
            # A client that is not reading never takes the 1001 close frame,
            # and the library waits for the frame to be written before its own
            # close timeout starts.
            for ws in self._clients:
                ws.transport.abort()
            await self._server.wait_closed()

    async def wait_closed(self) -> None:
        await self._server.wait_closed()

    def _process_request(
        self, connection: ServerConnection, request: Request
    ) -> Response | None:
        """Answer the health check, and decide who an upgrade request is from.

        Refuses with 403, and a ``[relay][security]`` log line, when the client
        cannot be identified or did not arrive over TLS. Otherwise stores the
        result as ``connection.client``, which ``_handler`` reads for the hand-off.

        This is the only place the request path is read, and only to recognise
        the health check. Nothing in the request chooses where the relay connects.
        """
        headers = request.headers
        if "Upgrade" not in headers:
            if request.path.partition("?")[0] == "/healthz":
                response = connection.respond(http.HTTPStatus.OK, '{"ok": true}\n')
                del response.headers["Content-Type"]
                response.headers["Content-Type"] = "application/json"
                return response
            return None  # the library answers 426
        s = self.settings
        try:
            connection.client = address.resolve(
                connection.remote_address[0],
                headers.get_all("X-Forwarded-For"),
                headers.get_all("X-Forwarded-Proto"),
                hops=s.trusted_proxy_hops,
                allow_insecure=s.allow_insecure,
            )
        except address.NotEncrypted as exc:
            self.log(f"[relay][security] refused: {exc}")
            return connection.respond(http.HTTPStatus.FORBIDDEN, "connection must arrive over TLS\n")
        except address.Refused as exc:
            self.log(f"[relay][security] refused: {exc}")
            return connection.respond(
                http.HTTPStatus.FORBIDDEN, "client address could not be established\n"
            )
        for origin in headers.get_all("Origin"):
            if origin.lower() in s.deny_origins:
                self.log(f"[relay][security] refused: origin {_quote(origin)} is on RELAY_DENY_ORIGINS")
                return connection.respond(http.HTTPStatus.FORBIDDEN, "origin not allowed\n")
        return None

    async def _handler(self, ws: ServerConnection) -> None:
        s = self.settings
        client = ws.client  # set by _process_request; read before contacting the game
        self._next_id += 1
        conn_id = self._next_id
        started = time.monotonic()
        counts = [0, 0]  # bytes client to game, bytes game to client; no hand-off
        origins = ws.request.headers.get_all("Origin")
        self.log(
            f"[relay] connect id={conn_id} client={client.address} "
            f"tls={'yes' if client.encrypted else 'no'} "
            f"origin={_quote(', '.join(origins)) if origins else '-'} "
            f"subprotocol={ws.subprotocol or '-'}"
        )
        key = address.cap_key(client.address)
        holding = False
        reason = "error"
        self._clients.add(ws)
        try:
            if self._slots >= s.max_connections:
                reason = "cap-total"
                await ws.close(1013, "relay is full")
                return
            if self._per_address.get(key, 0) >= s.max_connections_per_address:
                reason = "cap-address"
                await ws.close(1013, "too many connections from your address")
                return
            holding = True
            self._slots += 1
            self._per_address[key] = self._per_address.get(key, 0) + 1
            try:
                async with asyncio.timeout(GAME_CONNECT_TIMEOUT):
                    reader, writer = await asyncio.open_connection(s.game_host, s.game_port)
            except (OSError, TimeoutError) as exc:
                game = f"[{s.game_host}]" if ":" in s.game_host else s.game_host
                self.log(f"[relay] game unreachable at {game}:{s.game_port} ({type(exc).__name__})")
                reason = "game-unreachable"
                await ws.close(1011, "game unreachable")
                return
            try:
                if s.handoff == "proxy-v1":
                    writer.write(handoff.proxy_v1(client.address, s.game_port))
                reason = await self._copy(ws, reader, writer, counts)
            finally:
                if writer.transport.get_write_buffer_size():
                    # The game has stopped reading and the client is gone, so
                    # nothing queued will ever be delivered. A graceful close
                    # would hold the socket open until it was.
                    writer.transport.abort()
                else:
                    writer.close()
        except Exception as exc:
            reason = f"error ({type(exc).__name__})"
            raise
        finally:
            if holding:
                self._slots -= 1
                self._per_address[key] -= 1
                if not self._per_address[key]:
                    del self._per_address[key]
            self._clients.discard(ws)
            self.log(
                f"[relay] disconnect id={conn_id} client={client.address} "
                f"duration={time.monotonic() - started:.1f}s "
                f"bytes_in={counts[0]} bytes_out={counts[1]} reason={reason}"
            )

    async def _copy(
        self,
        ws: ServerConnection,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        counts: list[int],
    ) -> str:
        """Copy both ways until one side ends; return the disconnect reason."""
        s = self.settings
        # The longest keepalive lets a silent client live. The library's ping
        # waits behind a send the client is not reading, so it cannot enforce it.
        send_limit = (s.ping_interval or 0) + s.ping_timeout
        stalled = False
        client_first = "client-closed"  # the reason when nothing else explains the end

        async def game_to_client() -> None:
            nonlocal stalled
            while data := await reader.read(CHUNK):
                try:
                    async with asyncio.timeout(send_limit):
                        await ws.send(data)
                except TimeoutError:
                    # A close frame would queue behind the data it is not reading.
                    stalled = True
                    ws.transport.abort()
                    return
                counts[1] += len(data)

        async def client_to_game() -> None:
            while True:
                data = await ws.recv(decode=False)
                writer.write(data)
                counts[0] += len(data)
                await writer.drain()

        # The third waiter matters: when the game has stopped reading and sends
        # nothing, one copy loop is blocked in drain() and the other in read(),
        # and neither would notice the client leaving.
        from_game = asyncio.create_task(game_to_client())
        to_game = asyncio.create_task(client_to_game())
        client_gone = asyncio.create_task(ws.wait_closed())
        tasks = [from_game, to_game, client_gone]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            # A send to a client that has gone ends game_to_client too, in the
            # same step as client_gone; that is still the client leaving first.
            game_first = from_game.done() and not (
                not from_game.cancelled() and isinstance(from_game.exception(), ConnectionClosed)
            )
            if not game_first:
                # The client side ended first. What it sent before leaving is
                # still on its way: frames the library has queued, then the
                # write buffer, which drain() does not empty. The game gets the
                # ping timeout to take all of it; the caller aborts the rest.
                try:
                    async with asyncio.timeout(s.ping_timeout):
                        await asyncio.wait([to_game])
                        # End with a FIN after the last byte, and keep reading
                        # until the game closes. Closing a socket that still
                        # has unread game output in it sends a reset, and a
                        # reset throws away the client's bytes still queued in
                        # the relay's kernel for the game.
                        from_game.cancel()
                        await asyncio.wait([from_game])  # it may be in reader.read()
                        writer.write_eof()
                        while await reader.read(CHUNK):
                            pass
                        writer.close()
                        await writer.wait_closed()
                except TimeoutError:
                    client_first = "game-held-open"
                except OSError:
                    client_first = "game-closed"  # the game reset or dropped it
        finally:
            for task in tasks:
                task.cancel()
            results = await asyncio.gather(*tasks, return_exceptions=True)
        for result in results:
            if isinstance(result, Exception) and not isinstance(
                result, (ConnectionClosed, ConnectionError, asyncio.CancelledError)
            ):
                raise result
        if self._closing:
            return "shutdown"
        if stalled:
            return "ping-timeout"
        if game_first and not isinstance(results[0], ConnectionClosed):
            return "game-closed"  # EOF, or a reset from the game socket
        sent = ws.protocol.close_sent
        if sent is not None and not ws.protocol.close_rcvd_then_sent:  # the relay's side closed
            if sent.code == 1009:
                return "message-too-big"
            if sent.code == 1011 and sent.reason == "keepalive ping timeout":
                return "ping-timeout"
            if sent.code not in (1000, 1001):
                return f"error (close {sent.code})"
        # game-held-open: the client's last bytes may not have reached the game.
        return client_first


async def run(settings: Settings) -> None:
    """Run until SIGTERM or SIGINT, then close every connection (1001) and return."""
    relay = Relay(settings)
    await relay.start()
    loop = asyncio.get_running_loop()
    stopping: list[asyncio.Task] = []
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, lambda: stopping.append(asyncio.create_task(relay.close())))
    await relay.wait_closed()
    if stopping:
        await stopping[0]
