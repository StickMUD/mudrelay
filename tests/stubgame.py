"""A stand-in for a telnet game: a loopback TCP server that records what it gets."""

from __future__ import annotations

import asyncio

CHUNK = 65536
PREFIX = b"PROXY "


class StubConn:
    """One accepted connection, as the game sees it."""

    def __init__(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        read: bool,
        close_on_eof: bool = True,
    ):
        self.close_on_eof = close_on_eof
        self.reader = reader
        self.writer = writer
        self.received = bytearray()
        self.handoff: bytes | None = None
        self._head: bytearray | None = bytearray()  # undecided leading bytes
        self.sent = 0
        self.closed = asyncio.Event()
        self._changed = asyncio.Event()
        self._reading = asyncio.Event()
        if read:
            self._reading.set()
        self._task = asyncio.create_task(self._read_loop())

    async def _read_loop(self) -> None:
        try:
            while True:
                await self._reading.wait()
                data = await self.reader.read(CHUNK)
                if not data:
                    if self.close_on_eof:
                        self.writer.close()  # as a game does when its player is gone
                    break
                self._take(data)
                self._changed.set()
        except (ConnectionError, OSError):
            pass
        finally:
            if self._head is not None:
                self.received += self._head
                self._head = None
            self.closed.set()
            self._changed.set()

    def _take(self, data: bytes) -> None:
        """Split a leading hand-off line from the stream; append the rest."""
        if self._head is None:
            self.received += data
            return
        self._head += data
        head = self._head
        if len(head) < len(PREFIX) and PREFIX.startswith(head):
            return  # could still become "PROXY "
        if head.startswith(PREFIX):
            end = head.find(b"\r\n")
            if end < 0:
                return  # the line is not complete yet
            self.handoff = bytes(head[: end + 2])
            del head[: end + 2]
        self.received += head
        self._head = None

    def resume(self) -> None:
        self._reading.set()

    async def wait_received(self, n: int, timeout: float = 2.0) -> bytes:
        async with asyncio.timeout(timeout):
            while len(self.received) < n:
                self._changed.clear()
                if self.closed.is_set():
                    break
                await self._changed.wait()
        return bytes(self.received)

    async def send(self, data: bytes) -> None:
        for i in range(0, len(data), CHUNK):
            piece = data[i : i + CHUNK]
            self.writer.write(piece)
            await self.writer.drain()
            self.sent += len(piece)

    async def close(self) -> None:
        self.writer.close()
        try:
            await self.writer.wait_closed()
        except (ConnectionError, OSError):
            pass

    async def _shutdown(self) -> None:
        self._task.cancel()
        try:
            await self._task
        except asyncio.CancelledError:
            pass
        await self.close()


class StubGame:
    """Loopback TCP server on an ephemeral port."""

    def __init__(self) -> None:
        self.port = 0
        self.connections: list[StubConn] = []
        self.read = True
        self.close_on_accept = False
        self.close_on_eof = True
        self._server: asyncio.Server | None = None
        self._returned = 0
        self._arrived = asyncio.Event()

    async def start(self) -> None:
        self._server = await asyncio.start_server(self._accept, "127.0.0.1", 0)
        self.port = self._server.sockets[0].getsockname()[1]

    async def _accept(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        conn = StubConn(reader, writer, self.read, self.close_on_eof)
        self.connections.append(conn)
        self._arrived.set()
        if self.close_on_accept:
            await conn.close()

    async def next_conn(self, timeout: float = 2.0) -> StubConn:
        async with asyncio.timeout(timeout):
            while self._returned >= len(self.connections):
                self._arrived.clear()
                await self._arrived.wait()
        conn = self.connections[self._returned]
        self._returned += 1
        return conn

    async def close(self) -> None:
        if self._server is not None:
            self._server.close()
        for conn in self.connections:
            await conn._shutdown()
        if self._server is not None:
            await self._server.wait_closed()
