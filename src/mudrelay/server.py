"""The relay: WebSocket clients in, one fixed game port out, bytes copied unchanged."""

from __future__ import annotations

import asyncio
import http
import signal
from collections.abc import Callable, Sequence

from websockets.asyncio.server import Server, ServerConnection, serve
from websockets.exceptions import ConnectionClosed
from websockets.http11 import Request, Response
from websockets.typing import Subprotocol

from . import address, config, handoff
from .config import Settings

CHUNK = 65536
GAME_CONNECT_TIMEOUT = 5

# All three mean "the full telnet stream in binary frames"
# (https://mudstandards.org/websocket/), in the relay's order of preference.
KNOWN_SUBPROTOCOLS = ("telnet.mudstandards.org", "telnet", "binary")


def _print(line: str) -> None:
    print(line, flush=True)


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


class Relay:
    def __init__(self, settings: Settings, log: Callable[[str], None] = _print):
        self.settings = settings
        self.log = log
        self._server: Server | None = None
        self._clients: set[ServerConnection] = set()

    async def start(self) -> None:
        s = self.settings
        self._server = await serve(
            self._handler,
            s.bind_host,
            s.bind_port,
            process_request=self._process_request,
            select_subprotocol=select_subprotocol,
            compression=None,
            ping_interval=s.ping_interval,
            ping_timeout=s.ping_timeout,
            # A peer that does not answer a close within the ping timeout is as
            # unresponsive as one that misses a ping; the library default is 10 s.
            close_timeout=s.ping_timeout,
            max_size=None,
        )
        host = f"[{s.bind_host}]" if ":" in s.bind_host else s.bind_host
        self.log(f"[relay] listening on {host}:{self.port}")
        for warning in config.warnings(s):
            self.log(f"[relay] WARNING: {warning}")

    @property
    def port(self) -> int:
        return self._server.sockets[0].getsockname()[1]

    @property
    def active(self) -> int:
        return len(self._clients)

    async def close(self) -> None:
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
        return None

    async def _handler(self, ws: ServerConnection) -> None:
        self._clients.add(ws)
        try:
            s = self.settings
            client = ws.client  # set by _process_request; read before contacting the game
            try:
                async with asyncio.timeout(GAME_CONNECT_TIMEOUT):
                    reader, writer = await asyncio.open_connection(s.game_host, s.game_port)
            except (OSError, TimeoutError) as exc:
                game = f"[{s.game_host}]" if ":" in s.game_host else s.game_host
                self.log(f"[relay] game unreachable at {game}:{s.game_port} ({type(exc).__name__})")
                await ws.close(1011, "game unreachable")
                return
            try:
                if s.handoff == "proxy-v1":
                    writer.write(handoff.proxy_v1(client.address, s.game_port))
                await self._copy(ws, reader, writer)
            finally:
                if writer.transport.get_write_buffer_size():
                    # The game has stopped reading and the client is gone, so
                    # nothing queued will ever be delivered. A graceful close
                    # would hold the socket open until it was.
                    writer.transport.abort()
                else:
                    writer.close()
        finally:
            self._clients.discard(ws)

    async def _copy(
        self, ws: ServerConnection, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        s = self.settings
        # The longest keepalive lets a silent client live. The library's ping
        # waits behind a send the client is not reading, so it cannot enforce it.
        send_limit = (s.ping_interval or 0) + s.ping_timeout

        async def game_to_client() -> None:
            while data := await reader.read(CHUNK):
                try:
                    async with asyncio.timeout(send_limit):
                        await ws.send(data)
                except TimeoutError:
                    # A close frame would queue behind the data it is not reading.
                    ws.transport.abort()
                    return

        async def client_to_game() -> None:
            while True:
                writer.write(await ws.recv(decode=False))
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
            if not from_game.done():
                # The client side ended first. What it sent before leaving is
                # still on its way: frames the library has queued, then the
                # write buffer, which drain() does not empty. The game gets the
                # ping timeout to take all of it; the caller aborts the rest.
                try:
                    async with asyncio.timeout(s.ping_timeout):
                        await asyncio.wait([to_game])
                        writer.close()
                        await writer.wait_closed()
                except OSError:  # TimeoutError included
                    pass
        finally:
            for task in tasks:
                task.cancel()
            results = await asyncio.gather(*tasks, return_exceptions=True)
        for result in results:
            if isinstance(result, Exception) and not isinstance(
                result, (ConnectionClosed, ConnectionError, asyncio.CancelledError)
            ):
                raise result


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
