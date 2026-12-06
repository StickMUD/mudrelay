# mudrelay First Release Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ship `mudrelay` 0.1.0: a loopback WebSocket-to-TCP relay that carries an unchanged telnet byte stream to one configured game and tells the game the client's real address.

**Architecture:** One asyncio process. The `websockets` asyncio server does the handshake, pings, size cap and flow control; two copy loops per connection move bytes to and from an asyncio stream connected to the game. Address and hand-off rules are pure functions, unit-tested without sockets.

**Tech Stack:** Python 3.11+, `websockets>=17`, `pytest`, `pytest-asyncio`, `ruff`, setuptools, GitHub Actions.

**Spec:** `docs/superpowers/specs/2026-12-06-first-release-design.md`. Requirements R1 to R32 are in [issue #1](https://github.com/StickMUD/mudrelay/issues/1). Read both before any task.

## Global Constraints

- This repo is public and StickMUD's game repo is private. Never put StickMUD file paths, identifiers or internals in code, docs, commits, issues or pull requests here.
- Model layout and conventions on `../mudauth`. Read it; never change it.
- Python `>=3.11`. The only runtime dependency is `websockets>=17`.
- Every commit: `git commit -s`, Conventional Commit subject, no AI-tool attribution lines in commits or pull requests.
- Never log a payload byte, a request path or a query string. Values taken from a request are logged through `repr` and truncated to 200 characters.
- One task is one pull request. Branch from an up-to-date `main`, push to the `fork` remote, open the pull request against `StickMUD/mudrelay` `main`, then stop. The maintainer says when to merge. Never use `--force`, `--no-verify` or `git reset --hard`.
- Tests first: in every cycle, write the tests, run them and see them fail for the stated reason, then implement.
- Before every pull request: `.venv/bin/ruff check src tests` is clean and `.venv/bin/pytest -q` passes.
- Local setup, once: `python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"`.

## Review Focus

Conditions the spec implies but does not list as tests, most likely first. Each has a test in the task named.

1. **Connection slots leak when a connection ends abnormally** (game unreachable, ping timeout, error). Expected: the slot is always released, so the relay never reports "full" with nobody connected. Task 6.
2. **One side goes away during setup**: the game closes right after accepting, or the client leaves right after the handshake. Expected: both sockets end up closed, no exception escapes, nothing leaks. Task 5.
3. **The game sends a large burst and closes at once.** Expected: every byte reaches the client before the `1000` close. Task 5.
4. **The client leaves while the game has stopped reading.** Expected: the relay drops the connection promptly; it does not hang waiting to flush. Task 5.
5. **Address forms an operator will type**: `[::1]:4000`, `localhost:4000`, surrounding spaces, port `0` or `65536`. Expected: bracketed IPv6 and names work, bad ports are a configuration error naming the variable. Task 2.

## File Structure

| File | Responsibility | Created in |
|---|---|---|
| `pyproject.toml`, `.gitignore`, `README.md`, `AGENTS.md`, `CLAUDE.md` -> `AGENTS.md` | Packaging and repo rules | Task 1 |
| `.github/workflows/ci.yml` | ruff, pytest, build, DCO | Task 1 |
| `src/mudrelay/__init__.py` | `__version__` | Task 1 |
| `src/mudrelay/cli.py` | `main`, `serve`, `check`, `load_env_file` | Task 1, 2 |
| `src/mudrelay/config.py` | `Settings`, `load`, `warnings`, `KEYS` | Task 2, 4, 5, 6 |
| `src/mudrelay/server.py` | `Relay`, `run`, `select_subprotocol` | Task 2 to 6 |
| `src/mudrelay/address.py` | `Client`, `Refused`, `resolve`, `cap_key` | Task 4, 6 |
| `src/mudrelay/handoff.py` | `proxy_v1` | Task 4 |
| `docs/handoff-vectors.json` | Hand-off test vectors | Task 4 |
| `tests/stubgame.py`, `tests/conftest.py` | Stub game and shared fixtures | Task 2 |
| `tests/test_*.py` | One file per area, named in each task | Task 1 to 7 |
| `docs/protocol.md`, `docs/integrating.md`, `docs/deploy.md`, `deploy/`, `.env.example`, `SECURITY.md` | Operator and integrator docs | Task 7 |
| `.github/workflows/release.yml`, `MANIFEST.in`, `CHANGELOG.md` | Release | Task 8 |

---

### Task 0: Commit the spec and this plan

**Files:** `docs/superpowers/specs/2026-12-06-first-release-design.md`, `docs/superpowers/plans/2026-12-06-first-release.md` (both already written, on branch `docs/first-release-design`).

- [ ] **Step 1:** `git add docs/superpowers && git commit -s -m "docs: add the first-release design and implementation plan"`
- [ ] **Step 2:** `git push -u fork docs/first-release-design`, then `gh pr create --repo StickMUD/mudrelay --base main --head mpconley:docs/first-release-design` with a two-line body that links issue #1. Stop for the maintainer.

---

### Task 1: Scaffolding

Branch: `chore/scaffolding`. No relay code.

**Files:**
- Create: `pyproject.toml`, `.gitignore`, `README.md`, `AGENTS.md`, `CLAUDE.md` (symlink), `.github/workflows/ci.yml`, `src/mudrelay/__init__.py`, `src/mudrelay/cli.py`
- Test: `tests/test_cli.py`

**Interfaces:**
- Produces: `mudrelay.__version__: str` (`"0.1.0.dev0"`); `cli.load_env_file(path: str) -> dict[str, str]`; `cli.main(argv: list[str] | None = None) -> int`; console script `mudrelay = "mudrelay.cli:main"`; `python -m mudrelay.cli` works.

- [ ] **Step 1: Write `pyproject.toml`** from `../mudauth/pyproject.toml` with these differences: name `mudrelay`; description `WebSocket relay that carries a telnet MUD's byte stream to browser clients`; `dependencies = ["websockets>=17"]`; no `apple`/`ldmud` extras and no `ldmud_efun` entry point; `dev = ["ruff>=0.6", "pytest>=8", "pytest-asyncio>=0.24", "build", "twine"]`; classifiers add `Programming Language :: Python :: 3.14`, `Framework :: AsyncIO`, `Topic :: Internet :: Proxy Servers` and drop the authentication topic; keywords `mud, websocket, telnet, relay, proxy, gmcp`; URLs point at `StickMUD/mudrelay`, with `Standard = "https://mudstandards.org/websocket/"`; add

  ```toml
  [tool.pytest.ini_options]
  testpaths = ["tests"]
  asyncio_mode = "auto"
  ```

- [ ] **Step 2: Write `.gitignore`** (mudauth's, plus `.pytest_cache/` and `.ruff_cache/`), `src/mudrelay/__init__.py` (docstring and `__version__ = "0.1.0.dev0"`), and a `README.md` of three sentences: what mudrelay is, that it is not released yet, and a link to issue #1.

- [ ] **Step 3: Write the failing tests** in `tests/test_cli.py`:

  ```python
  def test_env_file_parses_comments_export_and_quotes(tmp_path):
      f = tmp_path / "e.env"
      f.write_text('# c\n\nRELAY_GAME=127.0.0.1:4000\nexport A="x y"\nB=\'z\'\nC=ab#c\n')
      assert cli.load_env_file(str(f)) == {"RELAY_GAME": "127.0.0.1:4000", "A": "x y", "B": "z", "C": "ab#c"}

  @pytest.mark.parametrize("cmd", ["serve", "check"])
  def test_missing_env_file_is_a_configuration_error(cmd, capsys):
      assert cli.main([cmd, "--env-file", "/nonexistent/mudrelay.env"]) == 2
      err = capsys.readouterr().err
      assert "[relay] configuration error:" in err and "/nonexistent/mudrelay.env" in err

  def test_version(capsys):
      with pytest.raises(SystemExit) as exc:
          cli.main(["--version"])
      assert exc.value.code == 0 and capsys.readouterr().out.strip() == f"mudrelay {mudrelay.__version__}"

  def test_a_command_is_required():
      with pytest.raises(SystemExit) as exc:
          cli.main([])
      assert exc.value.code == 2
  ```

- [ ] **Step 4:** Run `.venv/bin/pytest -q`. Expected: fails with `ModuleNotFoundError` or `AttributeError` on `cli`.
- [ ] **Step 5: Implement `cli.py`.** `load_env_file` has the same behaviour as mudauth's. `main` uses argparse with `--version`, `serve [--env-file F] [--bind HOST:PORT]` and `check [--env-file F]`. In this task both commands read the env file (unreadable file: print `[relay] configuration error: cannot read --env-file <path>: <error>` to stderr, return 2), then print `[relay] not implemented yet` to stderr and return 1. End the module with `if __name__ == "__main__": sys.exit(main())`.
- [ ] **Step 6:** Run `.venv/bin/pytest -q && .venv/bin/ruff check src tests`. Expected: 5 passed, ruff clean.
- [ ] **Step 7: Write `.github/workflows/ci.yml`:** mudauth's `ci.yml` with the matrix `["3.11", "3.12", "3.13", "3.14"]`, `pytest -q` in place of unittest, and this second job:

  ```yaml
    dco:
      if: github.event_name == 'pull_request'
      runs-on: ubuntu-latest
      steps:
        - uses: actions/checkout@v4
          with: { fetch-depth: 0, ref: "${{ github.event.pull_request.head.sha }}" }
        - name: Every commit carries a Signed-off-by trailer
          env:
            BASE: ${{ github.event.pull_request.base.sha }}
            HEAD: ${{ github.event.pull_request.head.sha }}
          run: |
            fail=0
            for c in $(git rev-list --no-merges "$BASE..$HEAD"); do
              if ! git log -1 --format=%B "$c" | git interpret-trailers --parse \
                   | grep -Eqi '^Signed-off-by: .+ <.+>$'; then
                echo "::error::commit $c has no Signed-off-by trailer"; fail=1
              fi
            done
            exit $fail
  ```

- [ ] **Step 8: Write `AGENTS.md`** (under 60 lines) covering: what the project is in two sentences; the public/private rule from Global Constraints, verbatim; setup, test and lint commands; tests first; DCO sign-off and Conventional Commits; no AI-tool attribution; fork-based pull requests, squash-merged by the maintainer; the never-log rule; pointers to the spec and to `../mudauth` as the model. Then `ln -s AGENTS.md CLAUDE.md`.
- [ ] **Step 9:** Verify the package builds: `.venv/bin/python -m build && .venv/bin/twine check dist/*`. Expected: `PASSED` for both files. Delete `dist/`.
- [ ] **Step 10:** Commit (`chore: add package skeleton, CLI stub, CI and contributor rules`), push, open the pull request, confirm both CI jobs are green with `gh pr checks`, stop.

---

### Task 2: Byte-transparent relay to a fixed destination

Branch: `feat/relay-core`. Covers R1 to R4, R7, R13, R25 to R27 (bind and game settings only).

**Files:**
- Create: `src/mudrelay/config.py`, `src/mudrelay/server.py`, `tests/stubgame.py`, `tests/conftest.py`, `tests/test_config.py`, `tests/test_relay.py`
- Modify: `src/mudrelay/cli.py`, `tests/test_cli.py`

**Interfaces:**
- Produces, `config.py`:

  ```python
  @dataclass(frozen=True)
  class Settings:
      bind_host: str            # default "127.0.0.1"
      bind_port: int            # default 7710; 0 is allowed (ephemeral)
      game_host: str
      game_port: int            # 1..65535
      allow_nonloopback_bind: bool = False
  KEYS: tuple[str, ...]         # every RELAY_* name load() reads
  def load(env: Mapping[str, str]) -> Settings      # raises ValueError naming the variable
  def warnings(settings: Settings) -> list[str]
  def is_loopback(host: str) -> bool                # "localhost" or a loopback IP literal
  ```

- Produces, `server.py`:

  ```python
  class Relay:
      def __init__(self, settings: Settings, log: Callable[[str], None] = ...): ...  # default prints with flush=True
      async def start(self) -> None   # binds, then logs "[relay] listening on <host>:<port>" and one
                                      # "[relay] WARNING: <text>" line per config.warnings() entry
      @property
      def port(self) -> int        # the port actually bound
      @property
      def active(self) -> int      # connections past the handshake and not yet finished
      async def close(self) -> None
  async def run(settings: Settings) -> None   # start a Relay and wait until it is closed
  ```

- Produces, `tests/stubgame.py`:

  ```python
  class StubGame:
      port: int
      connections: list[StubConn]      # in accept order
      read: bool = True                # False: accepted sockets are not read until StubConn.resume()
      async def start(self) -> None    # 127.0.0.1, ephemeral port
      async def close(self) -> None
      async def next_conn(self, timeout: float = 2.0) -> StubConn   # next connection not yet returned
  class StubConn:
      received: bytearray              # the stream; from Task 4, without the hand-off line
      handoff: bytes | None            # Task 4: the leading "PROXY ...\r\n" line, if the connection began with one
      sent: int                        # bytes written and drained so far
      closed: asyncio.Event            # the relay closed its end (EOF seen while reading)
      async def wait_received(self, n: int, timeout: float = 2.0) -> bytes   # until len(received) >= n
      async def send(self, data: bytes) -> None    # write in 64 KiB pieces, drain and add to `sent` after each
      async def close(self) -> None
      def resume(self) -> None
  ```

- Produces, `tests/conftest.py`: fixtures `game` and `decoy` (each a started `StubGame`), `lines` (`list[str]` receiving every log line), `make_relay` (async factory `await make_relay(**env) -> Relay`; base env `RELAY_BIND=127.0.0.1:0`, `RELAY_GAME=127.0.0.1:<game.port>`, keyword arguments are env names with string values; passes `log=lines.append`; closes relays at teardown); helpers `client(relay, path="/", headers=None, **kw)` (returns `websockets.asyncio.client.connect(...)` with `compression=None`), `async eventually(predicate, timeout=2.0)`, `unused_port() -> int`; and the fixture `spawn_relay`, an async factory `await spawn_relay(env: dict[str, str]) -> tuple[asyncio.subprocess.Process, int]` (runs `sys.executable -m mudrelay.cli serve`, reads stdout until the `listening on` line, returns the process and the port, kills it at teardown).

- [ ] **Step 1: Write `tests/stubgame.py` and `tests/conftest.py`** to the interfaces above.

- [ ] **Step 2: Write the failing tests** in `tests/test_config.py`:

  ```python
  def test_defaults():
      s = config.load({"RELAY_GAME": "127.0.0.1:4000"})
      assert (s.bind_host, s.bind_port, s.game_host, s.game_port) == ("127.0.0.1", 7710, "127.0.0.1", 4000)

  @pytest.mark.parametrize("env,expect", [
      ({"RELAY_GAME": "[::1]:4000"}, ("game_host", "::1")),
      ({"RELAY_GAME": "localhost:4000"}, ("game_host", "localhost")),
      ({"RELAY_GAME": "  127.0.0.1:4000  "}, ("game_port", 4000)),
      ({"RELAY_GAME": "g:1", "RELAY_BIND": "[::1]:0"}, ("bind_host", "::1")),
      ({"RELAY_GAME": "g:1", "RELAY_BIND": "0.0.0.0:7710", "RELAY_ALLOW_NONLOOPBACK_BIND": "1"}, ("bind_host", "0.0.0.0")),
  ])
  def test_accepted_forms(env, expect):
      assert getattr(config.load(env), expect[0]) == expect[1]

  @pytest.mark.parametrize("env,names", [
      ({}, "RELAY_GAME"),
      ({"RELAY_GAME": "4000"}, "RELAY_GAME"),
      ({"RELAY_GAME": "host:"}, "RELAY_GAME"),
      ({"RELAY_GAME": "host:0"}, "RELAY_GAME"),
      ({"RELAY_GAME": "host:65536"}, "RELAY_GAME"),
      ({"RELAY_GAME": "host:abc"}, "RELAY_GAME"),
      ({"RELAY_GAME": "g:1", "RELAY_BIND": "127.0.0.1:x"}, "RELAY_BIND"),
      ({"RELAY_GAME": "g:1", "RELAY_BIND": "0.0.0.0:7710"}, "RELAY_ALLOW_NONLOOPBACK_BIND"),
      ({"RELAY_GAME": "g:1", "RELAY_ALLOW_NONLOOPBACK_BIND": "yes"}, "RELAY_ALLOW_NONLOOPBACK_BIND"),
  ])
  def test_refused_forms(env, names):
      with pytest.raises(ValueError, match=names):
          config.load(env)

  def test_remote_game_host_is_a_warning_not_an_error():
      assert any("RELAY_GAME" in w for w in config.warnings(config.load({"RELAY_GAME": "192.0.2.5:4000"})))
      assert config.warnings(config.load({"RELAY_GAME": "127.0.0.1:4000"})) == []
  ```

- [ ] **Step 3:** Run `.venv/bin/pytest tests/test_config.py -q`. Expected: fails, `config` does not exist.
- [ ] **Step 4: Implement `config.py`.** Booleans accept exactly `0` or `1`; an empty value means the default; every `ValueError` message starts with the variable name.
- [ ] **Step 5:** Run again. Expected: all pass.

- [ ] **Step 6: Write the failing tests** in `tests/test_relay.py`. `ALL = bytes(range(256))`; `IAC_RUN = b"\xff\xff\xff\xfa\xc9Core.Hello {}\xff\xf0\xff\xfb\x18\xff\xff"`.

  | Test | Does | Asserts |
  |---|---|---|
  | `test_game_to_client_every_byte` | game sends `ALL` | concatenated client messages `== ALL`; every message `isinstance(m, bytes)` |
  | `test_client_to_game_every_byte` | client sends `ALL` | `await conn.wait_received(256) == ALL` |
  | `test_iac_run_split_across_game_chunks` | game sends `IAC_RUN` one byte per `send` | client concatenation `== IAC_RUN` |
  | `test_iac_run_split_across_client_frames` | for each `i` in `1..len-1`, client sends `IAC_RUN[:i]` then `IAC_RUN[i:]` | game received `== IAC_RUN * (len(IAC_RUN) - 1)` |
  | `test_text_frame_is_written_as_utf8` | client sends `"héllo\r\n"` (str) | game received `== "héllo\r\n".encode()` |
  | `test_empty_message_is_harmless` | client sends `b""` then `b"x"` | game received `== b"x"` |
  | `test_game_connection_opens_before_client_sends` | client connects, sends nothing | `await game.next_conn()` returns; game sends `b"\xff\xfd\x18"` and the client receives it |
  | `test_request_cannot_choose_destination` | parametrized over paths `/127.0.0.1:{decoy.port}`, `/?host=127.0.0.1&port={decoy.port}`, `/ws?target=127.0.0.1:{decoy.port}` and headers `Host`, `X-Forwarded-Host`, `X-Forwarded-Port`, `X-Destination` naming the decoy | bytes arrive at `game`; `decoy.connections == []` |
  | `test_healthz` | plain `GET /healthz` and `GET /healthz?x=1` | status 200, JSON body `== {"ok": True}` |
  | `test_other_plain_request_is_426` | plain `GET /other` | status 426; `game.connections == []` |
  | `test_upgrade_on_healthz_is_relayed` | WebSocket to `/healthz` | game bytes reach the client |
  | `test_start_logs_listening_and_warnings` | `make_relay(RELAY_GAME="192.0.2.5:4000")` | `lines` has `[relay] listening on 127.0.0.1:<relay.port>` and a line starting `[relay] WARNING:` |

- [ ] **Step 7:** Run `.venv/bin/pytest tests/test_relay.py -q`. Expected: fails, `server` does not exist.
- [ ] **Step 8: Implement `server.py`.** Use `websockets.asyncio.server.serve(handler, host, port, process_request=..., compression=None, ping_interval=None, max_size=None)`; later tasks replace the last three arguments. In `process_request(connection, request)`: when the request has no `Upgrade` header and its path without the query is `/healthz`, return `connection.respond(http.HTTPStatus.OK, '{"ok": true}\n')` with `Content-Type: application/json`; otherwise return `None`. In the handler: `asyncio.open_connection(game_host, game_port)` at once, then two tasks. Game to client: `reader.read(65536)`, `await ws.send(data)`. Client to game: `await ws.recv(decode=False)`, `writer.write`, `await writer.drain()`. Wait on both copy tasks and on `ws.wait_closed()` with `asyncio.wait(..., return_when=FIRST_COMPLETED)`. Whichever finishes first, cancel the rest and close the game socket in a `finally`. The third waiter matters: when the game has stopped reading and sends nothing, one copy loop is blocked in `drain()` and the other in `read()`, and neither notices the client leaving. Never read `request.path` anywhere else.
- [ ] **Step 9:** Run again. Expected: all pass.

- [ ] **Step 10: Write the failing tests** in `tests/test_cli.py` (replace the "not implemented" expectations; call `cli.main` through `asyncio.to_thread` in async tests):

  | Test | Asserts |
  |---|---|
  | `test_check_ok` | env file with `RELAY_GAME` at the stub game: returns 0; stdout has `RELAY_BIND: 127.0.0.1:7710`, `RELAY_GAME: 127.0.0.1:<port>` and `game at 127.0.0.1:<port>: ok`; the stub connection received `b""` |
  | `test_check_game_down` | `RELAY_GAME` at `unused_port()`: returns 1; stdout has `game at 127.0.0.1:<port>: unreachable` |
  | `test_check_warns` | `RELAY_GAME=192.0.2.5:4000`: returns 1; stdout has `  WARNING:` |
  | `test_check_and_serve_reject_bad_config` | `RELAY_GAME=nope` for both commands: returns 2; stderr has `[relay] configuration error: RELAY_GAME` |
  | `test_environment_beats_env_file` | file says port 4000, `monkeypatch.setenv("RELAY_GAME", ...)` says the stub: `check` reports the stub's port |
  | `test_serve_listens_and_reports_the_real_port` | `spawn_relay` with `RELAY_BIND=127.0.0.1:0`: the reported port answers `GET /healthz` with 200 |
  | `test_serve_bind_flag_overrides` | `serve --bind 127.0.0.1:0` with `RELAY_BIND=127.0.0.1:1` in the env: starts and reports a port that is not 1 |

- [ ] **Step 11:** Run. Expected: the new tests fail.
- [ ] **Step 12: Implement `serve` and `check` in `cli.py`.** Both build one mapping `{**env_file, **os.environ}` (no mutation of `os.environ`) and call `config.load`; a `ValueError` prints `[relay] configuration error: <message>` to stderr and returns 2. `serve` runs `asyncio.run(server.run(settings))` and returns 0 on `KeyboardInterrupt`. `check` prints one `NAME: value` line per setting, each warning as `  WARNING: <text>`, then probes the game with a blocking `socket.create_connection((host, port), timeout=3)` that is closed without sending, printing `game at <host>:<port>: ok` or `game at <host>:<port>: unreachable (<ExceptionClassName>)`. It returns 1 if there were warnings or the probe failed, else 0.
- [ ] **Step 13:** Run the whole suite and ruff. Expected: all pass, ruff clean.
- [ ] **Step 14:** Commit in logical pieces (`test:` and `feat:` subjects), push, open the pull request, stop.

---

### Task 3: Subprotocol selection

Branch: `feat/subprotocols`. Covers R5, R6.

**Files:**
- Modify: `src/mudrelay/server.py`
- Test: `tests/test_subprotocols.py`

**Interfaces:**
- Produces: `server.KNOWN_SUBPROTOCOLS = ("telnet.mudstandards.org", "telnet", "binary")`; `server.select_subprotocol(connection, offered: Sequence[str]) -> str | None`, passed to `serve(select_subprotocol=...)`.

- [ ] **Step 1: Write the failing test:**

  ```python
  @pytest.mark.parametrize("offered,selected", [
      (["telnet.mudstandards.org"], "telnet.mudstandards.org"),
      (["telnet"], "telnet"),
      (["binary"], "binary"),
      (["binary", "telnet", "telnet.mudstandards.org"], "telnet.mudstandards.org"),
      (["binary", "telnet"], "telnet"),
      (["nope", "binary"], "binary"),
      (None, None),
      (["nope"], None),
      (["TELNET"], None),
  ])
  async def test_selection(game, make_relay, offered, selected):
      relay = await make_relay()
      async with client(relay, subprotocols=offered) as ws:
          assert ws.subprotocol == selected
          conn = await game.next_conn()
          await conn.send(b"\xff\xfb\xc9")
          assert await ws.recv() == b"\xff\xfb\xc9"      # same framing in every case
          await ws.send(b"hi")
          assert await conn.wait_received(2) == b"hi"
  ```

- [ ] **Step 2:** Run `.venv/bin/pytest tests/test_subprotocols.py -q`. Expected: the cases that offer a name fail with `ws.subprotocol is None`.
- [ ] **Step 3: Implement `select_subprotocol`**: the first name in `KNOWN_SUBPROTOCOLS` that is in `offered`, else `None`. Do not pass `subprotocols=` to `serve`; the library's default selector would reject the `None` cases.
- [ ] **Step 4:** Run the whole suite and ruff. Expected: all pass.
- [ ] **Step 5:** Commit (`feat: select the telnet subprotocol the client offered`), push, open the pull request, stop.

---

### Task 4: Client address and hand-off

Branch: `feat/client-address-handoff`. Covers R8 to R11 and the address parts of R31.

**Files:**
- Create: `src/mudrelay/address.py`, `src/mudrelay/handoff.py`, `docs/handoff-vectors.json`, `tests/test_address.py`, `tests/test_handoff.py`, `tests/test_handoff_wire.py`
- Modify: `src/mudrelay/config.py`, `src/mudrelay/server.py`, `src/mudrelay/cli.py` (new `check` lines), `tests/conftest.py`, `tests/test_config.py`

**Interfaces:**
- Produces, `address.py`:

  ```python
  class Refused(Exception): ...          # str(exc) is a log-safe reason
  @dataclass(frozen=True)
  class Client:
      address: ipaddress.IPv4Address | ipaddress.IPv6Address   # IPv4-mapped IPv6 already converted to IPv4
      encrypted: bool
  def resolve(peer: str, forwarded_for: Sequence[str], forwarded_proto: Sequence[str],
              *, hops: int, allow_insecure: bool) -> Client    # raises Refused
  ```

  `forwarded_for` and `forwarded_proto` are all the lines of each header, in order, as `request.headers.get_all(...)` returns them.
- Produces, `handoff.py`: `proxy_v1(address: IPv4Address | IPv6Address, game_port: int) -> bytes`.
- Produces, `config.Settings`: `trusted_proxy_hops: int = 1`, `handoff: str = "proxy-v1"` (or `"off"`), `allow_insecure: bool = False`.
- Produces, `tests/conftest.py`: `PROXY_HEADERS = {"X-Forwarded-For": "203.0.113.7", "X-Forwarded-Proto": "https"}`, which becomes the default for `client(...)`'s `headers`. Pass `headers={}` for none.
- Produces, `server.py`: the handshake stores the resolved `Client` as `connection.client` for the handler.
- Produces, `tests/stubgame.py`: when a connection's first bytes are `PROXY `, the stub moves everything up to and including the first CR LF into `StubConn.handoff` and keeps only what follows in `received`. A line that only starts later is not stripped, so a test of `received` also proves the line came first. Earlier tests that compare `received` with client bytes then pass unchanged.

- [ ] **Step 1: Write `docs/handoff-vectors.json`:**

  ```json
  {
    "game_port": 4000,
    "accepted": [
      {"forwarded": "203.0.113.7", "line": "PROXY TCP4 203.0.113.7 127.0.0.1 0 4000\r\n"},
      {"forwarded": "127.0.0.1", "line": "PROXY TCP4 127.0.0.1 127.0.0.1 0 4000\r\n"},
      {"forwarded": "2001:db8::7", "line": "PROXY TCP6 2001:db8::7 ::1 0 4000\r\n"},
      {"forwarded": "2001:0DB8:0:0:0:0:0:7", "line": "PROXY TCP6 2001:db8::7 ::1 0 4000\r\n"},
      {"forwarded": "::1", "line": "PROXY TCP6 ::1 ::1 0 4000\r\n"},
      {"forwarded": "ffff:ffff:ffff:ffff:ffff:ffff:ffff:ffff", "line": "PROXY TCP6 ffff:ffff:ffff:ffff:ffff:ffff:ffff:ffff ::1 0 4000\r\n"},
      {"forwarded": "::ffff:203.0.113.7", "line": "PROXY TCP4 203.0.113.7 127.0.0.1 0 4000\r\n"},
      {"forwarded": "::ffff:cb00:7107", "line": "PROXY TCP4 203.0.113.7 127.0.0.1 0 4000\r\n"}
    ],
    "refused": ["", "unknown", "example.com", "203.0.113.7:51234", "[2001:db8::7]", "fe80::1%eth0", "010.0.0.1", "203.0.113", "203.0.113.7/32"]
  }
  ```

- [ ] **Step 2: Write the failing tests** in `tests/test_handoff.py` and `tests/test_address.py`. `LOOP = "127.0.0.1"`; `res = functools.partial(address.resolve, hops=1, allow_insecure=False)`.

  ```python
  VECTORS = json.loads((ROOT / "docs" / "handoff-vectors.json").read_text())

  @pytest.mark.parametrize("v", VECTORS["accepted"])
  def test_accepted_vector(v):
      c = res(LOOP, [v["forwarded"]], ["https"])
      line = handoff.proxy_v1(c.address, VECTORS["game_port"])
      assert line == v["line"].encode("ascii") and len(line) <= 107

  @pytest.mark.parametrize("forwarded", VECTORS["refused"])
  def test_refused_vector(forwarded):
      with pytest.raises(address.Refused):
          res(LOOP, [forwarded], ["https"])
  ```

  | `test_address.py` case | Call | Expected |
  |---|---|---|
  | forged element left of the trusted hop | `res(LOOP, ["6.6.6.6, 203.0.113.7"], ["https"])` | address `203.0.113.7` |
  | forged separate line | `res(LOOP, ["6.6.6.6", "203.0.113.7"], ["https"])` | `203.0.113.7` |
  | two hops | `resolve(LOOP, ["6.6.6.6, 198.51.100.2, 10.0.0.5"], ["https"], hops=2, allow_insecure=False)` | `198.51.100.2` |
  | chain shorter than hops | same with `["10.0.0.5"]`, `hops=2` | `Refused` |
  | spaces and empty elements | `res(LOOP, [" 203.0.113.7 , "], ["https"])` | `203.0.113.7` |
  | header missing | `res(LOOP, [], ["https"])` | `Refused` |
  | peer is not loopback | `res("192.0.2.9", ["203.0.113.7"], ["https"])` | `Refused` |
  | loopback peers | peers `::1` and `::ffff:127.0.0.1` | accepted |
  | encrypted | proto `["https"]`, `["HTTPS"]`, `["wss"]`, `["http", "https"]` | `encrypted is True` |
  | not encrypted | proto `[]`, `["http"]`, `["https, http"]`, `["https", "http"]` | `Refused`; with `allow_insecure=True`, `encrypted is False` |
  | direct mode | `resolve("192.0.2.9", ["6.6.6.6"], ["https"], hops=0, allow_insecure=True)` | address `192.0.2.9`, `encrypted is False` |
  | direct mode without the switch | same with `allow_insecure=False` | `Refused` |
  | reason is log-safe | `Refused` for a 5000-character element | `len(str(exc)) < 300` |

- [ ] **Step 3:** Run both files. Expected: fail, modules do not exist.
- [ ] **Step 4: Implement `address.py` and `handoff.py`.** Refuse any element containing `%` before parsing. Parse with `ipaddress.ip_address` after stripping. Convert with `.ipv4_mapped`. The encryption value is the last comma-separated item of the last `X-Forwarded-Proto` line. `proxy_v1` uses `str(address)` and the loopback of the same family.
- [ ] **Step 5:** Run again. Expected: all pass.

- [ ] **Step 6: Write the failing config tests** (add to `tests/test_config.py`): defaults `(1, "proxy-v1", False)`; `RELAY_TRUSTED_PROXY_HOPS` of `-1`, `1.5` or `x` raises naming it; `RELAY_HANDOFF=proxyv2` raises naming it; `RELAY_TRUSTED_PROXY_HOPS=0` without `RELAY_ALLOW_INSECURE=1` raises naming both; `warnings()` has one entry each for `RELAY_ALLOW_INSECURE=1`, `RELAY_HANDOFF=off` and hops `0`.
- [ ] **Step 7: Write the failing wire tests** in `tests/test_handoff_wire.py`. After this step `client(...)` sends `PROXY_HEADERS` by default.

  | Test | Does | Asserts |
  |---|---|---|
  | `test_handoff_precedes_client_bytes_ipv4` | connect, send `b"look\r\n"` | `conn.handoff == f"PROXY TCP4 203.0.113.7 127.0.0.1 0 {game.port}\r\n".encode()`; `conn.received == b"look\r\n"` |
  | `test_handoff_ipv6` | `X-Forwarded-For: 2001:db8::7` | `conn.handoff == f"PROXY TCP6 2001:db8::7 ::1 0 {game.port}\r\n".encode()` |
  | `test_handoff_arrives_without_client_input` | connect, send nothing | `eventually(lambda: conn.handoff is not None)`; it equals the line |
  | `test_handoff_off` | `RELAY_HANDOFF=off`, send `b"x"` | `conn.handoff is None`; received `== b"x"` |
  | `test_stub_strips_only_a_leading_line` | unit test of `StubGame` with no relay: a raw socket sends `b"look\r\nPROXY TCP4 6.6.6.6 127.0.0.1 0 1\r\n"` | `handoff is None`; `received` is all of it |
  | `test_forged_header_is_ignored` | `X-Forwarded-For: 6.6.6.6, 203.0.113.7` | hand-off names `203.0.113.7` |
  | `test_unresolvable_address_is_refused` | parametrized: no headers; `X-Forwarded-For: unknown`; hops 2 with one element | `InvalidStatus` with `response.status_code == 403`; `game.connections == []`; one line in `lines` starts with `[relay][security] refused` |
  | `test_plain_client_is_refused` | `X-Forwarded-Proto: http` | 403; `game.connections == []` |
  | `test_plain_client_allowed_by_switch` | same with `RELAY_ALLOW_INSECURE=1` | relays; hand-off present |
  | `test_direct_mode` | `RELAY_TRUSTED_PROXY_HOPS=0`, `RELAY_ALLOW_INSECURE=1`, `headers={"X-Forwarded-For": "6.6.6.6"}` | hand-off names `127.0.0.1` |
  | `test_healthz_needs_no_headers` | plain `GET /healthz`, no forwarding headers | 200 |

- [ ] **Step 8:** Run. Expected: the new tests fail; existing relay tests fail until `client(...)` sends the default headers and the stub strips the line.
- [ ] **Step 9: Implement.** Add the three settings to `config.py` and to `check`'s output. In `process_request`, for upgrade requests only: call `address.resolve(connection.remote_address[0], headers.get_all("X-Forwarded-For"), headers.get_all("X-Forwarded-Proto"), ...)`; on `Refused`, log `[relay][security] refused: <reason>` and return `connection.respond(http.HTTPStatus.FORBIDDEN, body)` where the body is exactly `client address could not be established\n` or `connection must arrive over TLS\n`; on success set `connection.client`. In the handler, write `handoff.proxy_v1(...)` as the first bytes on the game socket unless `settings.handoff == "off"`. Update `tests/conftest.py`.
- [ ] **Step 10:** Run the whole suite and ruff. Expected: all pass.
- [ ] **Step 11:** Commit, push, open the pull request, stop.

---

### Task 5: Lifetime, pings and backpressure

Branch: `feat/lifetime`. Covers R14 to R18.

**Files:**
- Modify: `src/mudrelay/config.py`, `src/mudrelay/server.py`, `src/mudrelay/cli.py` (new `check` lines), `tests/conftest.py`, `tests/test_config.py`
- Test: `tests/test_lifetime.py`

**Interfaces:**
- Produces, `config.Settings`: `ping_interval: float | None = 30.0` (`None` when `RELAY_PING_INTERVAL=0`), `ping_timeout: float = 20.0`.
- Produces, `server.run`: installs `SIGTERM` and `SIGINT` handlers that call `Relay.close()`, then returns, so `serve` exits 0.
- Produces, `tests/conftest.py`: `async raw_ws(relay, headers=PROXY_HEADERS) -> tuple[StreamReader, StreamWriter]`, which performs the HTTP upgrade by hand over a plain socket and never answers pings; and `close_code(data: bytes) -> int`, which returns the code of the last close frame (`0x88`) in raw server bytes.

- [ ] **Step 1: Write the failing config tests:** defaults `(30.0, 20.0)`; `RELAY_PING_INTERVAL=0` gives `None`; `RELAY_PING_INTERVAL` of `-1` or `x`, and `RELAY_PING_TIMEOUT` of `0` or `x`, raise naming the variable.
- [ ] **Step 2: Write the failing tests** in `tests/test_lifetime.py`:

  | Test | Does | Asserts |
  |---|---|---|
  | `test_game_close_delivers_everything_then_1000` | game sends 1 MiB of `os.urandom` then closes | client's concatenated messages `==` the payload; then `ConnectionClosedOK`; `ws.close_code == 1000` |
  | `test_client_close_closes_game` | client closes | `conn.closed` set within 2 s |
  | `test_client_abort_closes_game` | `ws.transport.abort()` | `conn.closed` set within 2 s |
  | `test_game_unreachable_is_1011` | `RELAY_GAME=127.0.0.1:<unused_port()>` | `ConnectionClosedError`; `rcvd.code == 1011`; `rcvd.reason == "game unreachable"`; a line in `lines` contains `game unreachable` |
  | `test_game_closes_right_after_accept` | stub closes each connection on accept | client sees `1000`; `eventually(lambda: relay.active == 0)` |
  | `test_client_leaves_right_after_handshake` | client closes immediately | `conn.closed` set; `relay.active == 0` |
  | `test_ping_timeout_drops_client` | `RELAY_PING_INTERVAL=0.2`, `RELAY_PING_TIMEOUT=0.2`, `raw_ws` that only reads | `close_code(data) == 1011` within 3 s; `conn.closed` set |
  | `test_answering_client_survives_pings` | same settings, normal client, wait 1 s | `ws.close_code is None`; game bytes still reach it |
  | `test_slow_game_stalls_client` | `game.read = False`; client sends 64 MiB in 64 KiB messages, counting bytes sent | once the count has not grown for 0.5 s it is `<= 48 MiB`; after `conn.resume()` the game's SHA-256 of all 64 MiB matches |
  | `test_slow_client_stalls_game` | client never calls `recv`; game sends 64 MiB | once `conn.sent` has not grown for 0.5 s it is `<= 48 MiB`; after the client reads everything, the SHA-256 matches |
  | `test_client_leaves_while_game_is_stalled` | `game.read = False`, game sends nothing; client sends 64 KiB messages in a background task until a send has made no progress for 0.5 s (so the relay is blocked writing to the game), then `ws.transport.abort()` | `eventually(lambda: relay.active == 0)` within 2 s; then `conn.resume()`, and `conn.closed` is set within 2 s |
  | `test_close_sends_1001` | two clients, then `await relay.close()` | both see `rcvd.code == 1001`; both stub connections closed; `relay.active == 0` |
  | `test_sigterm_closes_cleanly` | `spawn_relay`, one client, `proc.send_signal(signal.SIGTERM)` | client sees `1001`; `await proc.wait() == 0` within 5 s |

- [ ] **Step 3:** Run `.venv/bin/pytest tests/test_lifetime.py -q`. Expected: at least the `game unreachable` reason, ping-timeout, `1001` and SIGTERM tests fail. Record in the pull request which tests already passed before Step 4.
- [ ] **Step 4: Implement.** Pass `ping_interval` and `ping_timeout` to `serve`. Wrap the game connect in `asyncio.timeout(5)`; on `OSError` or timeout, `await ws.close(1011, "game unreachable")` and log it. On game EOF, finish sending what was read, then `await ws.close(1000)`. Cancel the sibling copy loop and close the game socket in a `finally`, without awaiting a drain on a socket that is being abandoned (use `writer.transport.abort()` when the client has gone). `Relay.close()` calls the server's `close()` (the library sends `1001`) and awaits `wait_closed()`. `run` uses `loop.add_signal_handler`.
- [ ] **Step 5:** Run the whole suite three times (`for i in 1 2 3; do .venv/bin/pytest -q || break; done`) and ruff. Expected: all pass every time. A test that fails one run in three is a bug in the test or the relay; fix it, do not retry it.
- [ ] **Step 6:** Commit, push, open the pull request, stop.

---

### Task 6: Limits and logging

Branch: `feat/limits-logging`. Covers R19 to R23.

**Files:**
- Modify: `src/mudrelay/config.py`, `src/mudrelay/address.py`, `src/mudrelay/server.py`, `src/mudrelay/cli.py` (new `check` lines), `tests/test_config.py`, `tests/test_address.py`
- Test: `tests/test_limits.py`, `tests/test_logging.py`

**Interfaces:**
- Produces, `config.Settings`: `max_message_bytes: int = 65536`, `max_connections: int = 500`, `max_connections_per_address: int = 8`, `deny_origins: frozenset[str] = frozenset()` (lowercased), `compression: bool = False`, `unknown_keys: tuple[str, ...] = ()`.
- Produces, `address.cap_key(address: IPv4Address | IPv6Address) -> str`: the address for IPv4, the `/64` network for IPv6.

- [ ] **Step 1: Write the failing unit tests.** `cap_key`: `203.0.113.7` gives `"203.0.113.7"`; `2001:db8:1:2::1` and `2001:db8:1:2:ffff::9` give the same key; `2001:db8:1:3::1` gives a different one. Config: the five defaults above; each numeric cap rejects `0`, `-1` and `x` naming its variable; `RELAY_DENY_ORIGINS=" https://Evil.example , https://bad.example "` gives `frozenset({"https://evil.example", "https://bad.example"})`; `RELAY_COMPRESSION=on` raises; `{"RELAY_GAME": "g:1", "RELAY_MAX_CONECTIONS": "5"}` loads, sets `unknown_keys == ("RELAY_MAX_CONECTIONS",)` and yields a warning that names it.
- [ ] **Step 2: Write the failing tests** in `tests/test_limits.py`:

  | Test | Settings | Asserts |
  |---|---|---|
  | `test_message_cap` | `RELAY_MAX_MESSAGE_BYTES=1024` | 1024 bytes arrive at the game; 1025 bytes close the client with `1009`; `conn.closed` set |
  | `test_total_cap` | `RELAY_MAX_CONNECTIONS=2`, three clients with different addresses | third: `rcvd.code == 1013`, `rcvd.reason == "relay is full"`; `len(game.connections) == 2` |
  | `test_slot_is_released_on_close` | `RELAY_MAX_CONNECTIONS=1` | connect, close, `eventually(relay.active == 0)`, connect again and relay bytes |
  | `test_slot_is_released_when_game_is_unreachable` | `RELAY_MAX_CONNECTIONS=1`, `RELAY_GAME` at an unused port | two clients in turn both get `1011`, neither `1013` |
  | `test_slot_is_released_after_ping_timeout` | `RELAY_MAX_CONNECTIONS=1`, pings `0.2`/`0.2`, a `raw_ws` that times out | a normal client then connects and relays |
  | `test_per_address_cap` | `RELAY_MAX_CONNECTIONS_PER_ADDRESS=1` | second client from `203.0.113.7`: `1013`, reason `"too many connections from your address"`; a client from `198.51.100.2` relays |
  | `test_per_address_cap_counts_ipv6_by_64` | same | `2001:db8:1:2::1` then `2001:db8:1:2:ffff::9`: second gets `1013`; `2001:db8:1:3::1` relays |
  | `test_mapped_and_plain_ipv4_share_a_slot` | same | `::ffff:203.0.113.7` then `203.0.113.7`: second gets `1013` |
  | `test_origin_deny_list` | `RELAY_DENY_ORIGINS=https://evil.example` | `Origin: https://EVIL.example` gives 403 with body `origin not allowed\n` and no game connection; `Origin: https://good.example` relays; no `Origin` relays |
  | `test_compression_off_by_default` | client with `compression="deflate"` | `ws.response.headers.get("Sec-WebSocket-Extensions") is None` |
  | `test_compression_on` | `RELAY_COMPRESSION=1`, same client | that header contains `permessage-deflate`; `ALL` survives both directions |

- [ ] **Step 3: Write the failing tests** in `tests/test_logging.py`. `MARK = "s3cr3t-marker-9f2c"`.

  | Test | Asserts |
  |---|---|
  | `test_connect_line` | with `Origin: https://client.example` and subprotocol `telnet`, a line matches `^\[relay\] connect id=\d+ client=203\.0\.113\.7 tls=yes origin='https://client\.example' subprotocol=telnet$` |
  | `test_connect_line_without_origin_or_subprotocol` | the line ends `origin=- subprotocol=-` |
  | `test_disconnect_line_counts_bytes` | client sends 5 bytes, game sends 7, client closes: a line matches `^\[relay\] disconnect id=(\d+) client=203\.0\.113\.7 duration=\d+\.\ds bytes_in=5 bytes_out=7 reason=client-closed$` with the connect line's id |
  | `test_reason` | parametrized over scenarios from Task 5 and this task: `game-closed`, `game-unreachable`, `ping-timeout`, `message-too-big`, `cap-total`, `cap-address`, `shutdown` each appear as the disconnect reason |
  | `test_one_connect_and_one_disconnect_per_handshake` | after each scenario above: exactly one connect line and one disconnect line, same id |
  | `test_hostile_origin_is_contained` | `Origin: https://a'b "c` followed by 300 `x`: the connect line is one line, the origin field is a `repr` and at most 210 characters |
  | `test_nothing_secret_is_logged` | `MARK` is put in the path, the query string and the payload in both directions, across: an accepted connection, a refused one (no forwarding headers), a plain `GET /x?token=MARK`, `GET /healthz?MARK`, and a malformed request line containing `MARK`. Neither `"\n".join(lines)` nor `capfd.readouterr()` (out and err) contains `MARK` |
  | `test_library_logging_stays_off` | with `logging.basicConfig(level=logging.DEBUG)` set by the test, one full connection with payload `MARK`: `capfd` output contains neither `MARK` nor `websockets` |

- [ ] **Step 4:** Run both files. Expected: fail.
- [ ] **Step 5: Implement.** Pass `max_size=settings.max_message_bytes` and `compression="deflate" if settings.compression else None` to `serve`. Origin check in `process_request`, after the address checks, comparing `Origin` lowercased against `deny_origins`. Keep one counter for the total and a `dict[str, int]` keyed by `address.cap_key`; take the slot at the top of the handler and release it in a `finally` that covers every exit. When a cap is reached, `await ws.close(1013, reason)` with the exact reasons in the tests. Log the connect line as soon as the handler starts, before the cap check, and exactly one disconnect line in the same `finally`. Byte counts exclude the hand-off. Detect `ping-timeout` from the `ConnectionClosed` exception: `exc.sent` has code 1011 and reason `keepalive ping timeout`; detect `message-too-big` from `exc.sent.code == 1009`. Silence the library: on `logging.getLogger("websockets")` install a `NullHandler` and set `propagate = False`, at import of `server.py`. Log an unexpected handler exception as `reason=error` with the exception class name only.
- [ ] **Step 6:** Run the whole suite three times and ruff. Expected: all pass every time.
- [ ] **Step 7:** Commit, push, open the pull request, stop.

---

### Task 7: Deploy and integration docs

Branch: `docs/deploy-integration`. Covers R12, R28 to R30 (except the changelog and the release).

**Files:**
- Create: `docs/protocol.md`, `docs/integrating.md`, `docs/deploy.md`, `deploy/mudrelay.service`, `deploy/nginx/mudrelay.conf`, `deploy/apache/mudrelay.conf`, `.env.example`, `SECURITY.md`, `tests/test_docs.py`
- Modify: `README.md`

Write for the reader named in the spec's "Documents shipped" table. Use `mud.example` and documentation address ranges throughout. Take structure and tone from the matching mudauth file.

- [ ] **Step 1: Write the failing tests** in `tests/test_docs.py`:

  | Test | Asserts |
  |---|---|
  | `test_env_example_names_every_setting` | every name in `config.KEYS` appears in `.env.example` |
  | `test_readme_names_every_setting` | every name in `config.KEYS` appears in `README.md` |
  | `test_env_example_loads` | uncommenting nothing, `config.load(cli.load_env_file(".env.example"))` succeeds |
  | `test_protocol_doc_shows_every_vector` | for each accepted vector, its line with CR LF written as the four characters `\r\n` appears in `docs/protocol.md` |
  | `test_docs_document_every_close_code` | `1000`, `1001`, `1009`, `1011`, `1013` each appear in `docs/protocol.md` |
  | `test_no_private_references` | no file under `docs/` (outside `docs/superpowers/`), `deploy/`, `README.md`, `SECURITY.md` or `.env.example` contains `stickmud.com` or `/StickMUD/StickMUD` |

- [ ] **Step 2:** Run. Expected: fail, files missing.
- [ ] **Step 3: Write `docs/protocol.md`.** Two parts. For web clients: the URL is whatever the operator publishes; subprotocol names and the selection rule, with the warning that a browser offering only unknown names fails the connection on its own side, so offer a known name or no list; framing (R1 to R3); what is refused at the handshake and with which status; the close-code table from the spec; pings; the message size cap. For games: the hand-off format, every rule in the spec's "Hand-off" section, the vector table generated from `docs/handoff-vectors.json`, and a pointer to that file.
- [ ] **Step 4: Write `docs/integrating.md`.** The nine-point contract from the spec's "The game's half of the contract" section, each point with one sentence of why; a parsing walk-through in driver-neutral pseudocode; a short note for LPC drivers and for servers with native PROXY protocol support; the MSSP section (`WEBSOCKET` as a comma-separated list of URIs, for example `wss://mud.example/ws`, and optionally `WEBSOCKET_SUBPROTOCOLS`).
- [ ] **Step 5: Write `deploy/` and `docs/deploy.md`.**
  - `deploy/mudrelay.service`: mudauth's unit with user and group `mudrelay`, `EnvironmentFile=/etc/mudrelay/.env`, `ExecStart=/home/mudrelay/.local/bin/mudrelay serve`, the same hardening lines, `Restart=on-failure`.
  - `deploy/nginx/mudrelay.conf`: `location /ws` with `proxy_pass http://127.0.0.1:7710`, HTTP/1.1, `Upgrade` and `Connection` headers through a `map $http_upgrade $connection_upgrade` documented at `http{}` scope, `Host`, `X-Forwarded-For $proxy_add_x_forwarded_for`, `X-Forwarded-Proto $scheme`, `proxy_read_timeout 1h` and `proxy_send_timeout 1h`, `proxy_buffering off`, `limit_req zone=relay burst=10 nodelay` with the zone `rate=30r/m` documented at `http{}` scope, and `access_log off` with a comment explaining the query string.
  - `deploy/apache/mudrelay.conf`: modules to enable (`proxy`, `proxy_http`, `proxy_wstunnel`, `headers`, `setenvif`); `ProxyPass /ws http://127.0.0.1:7710/ws upgrade=websocket timeout=3600` (Apache 2.4.47 or later, stated); `ProxyAddHeaders On` with mudauth's warning; `RequestHeader set X-Forwarded-Proto "expr=%{REQUEST_SCHEME}"`, which reports the real scheme and replaces any value the client sent, so the block is safe even if it is pasted into a plain-HTTP vhost (Apache 2.4.10 or later); `SetEnvIf Request_URI "^/ws" relay_nolog` with `CustomLog ... env=!relay_nolog`; the rate-limit note pointing to `mod_qos` or `mod_evasive`.
  - `docs/deploy.md`: install, the env file, the unit, both proxies, the game's reserved port and its firewall rule, `mudrelay check`, the health endpoint, what a restart of each process does to players, the multi-proxy rules from the spec (the edge refuses plain HTTP, the inner proxy passes the edge's scheme through and accepts connections only from the edge), the same-host limitation, and running a second instance.
- [ ] **Step 6: Write `.env.example`** (every setting, annotated, defaults commented out, `RELAY_GAME=127.0.0.1:4000` set), **`SECURITY.md`** (reporting route as in mudauth; scope notes: loopback bind, the hop count, `RELAY_ALLOW_INSECURE`, the game's duty to firewall its relay port, no payload logging) and the full **`README.md`** (what and why, the diagram, install, run, the configuration table, links to the three docs).
- [ ] **Step 7:** Run the whole suite and ruff. Expected: all pass.
- [ ] **Step 8:** If `nginx` or `apachectl` is installed locally, run the snippets through `nginx -t` or `apachectl configtest` inside a minimal wrapper config and record the result in the pull request body. If neither is installed, say so there.
- [ ] **Step 9:** Commit, push, open the pull request, stop.

---

### Task 8: Release 0.1.0

Branch: `chore/release-0.1.0`. Covers R30. The tag itself is the maintainer's.

**Files:**
- Create: `.github/workflows/release.yml`, `MANIFEST.in`, `CHANGELOG.md`
- Modify: `src/mudrelay/__init__.py`, `README.md` (install line)

- [ ] **Step 1:** Set `__version__ = "0.1.0"`.
- [ ] **Step 2: Write `.github/workflows/release.yml`:** mudauth's, with `mudrelay` in the version check, the 3.11 to 3.14 matrix and `pytest -q`.
- [ ] **Step 3: Write `MANIFEST.in`:**

  ```
  include .env.example
  recursive-include deploy *
  recursive-include docs *.md *.json
  prune docs/superpowers
  recursive-include tests *.py
  ```

- [ ] **Step 4: Write `CHANGELOG.md`** with a `## 0.1.0 — unreleased` entry: one line each for the relay, the hand-off, the limits, the two commands and the docs. The maintainer dates it when tagging.
- [ ] **Step 5: Verify the build.** Run `.venv/bin/python -m build && .venv/bin/twine check dist/*`. Expected: `PASSED` twice. Then `tar tzf dist/mudrelay-0.1.0.tar.gz` lists `deploy/nginx/mudrelay.conf`, `docs/protocol.md`, `docs/handoff-vectors.json` and `tests/stubgame.py`, and nothing under `docs/superpowers/`.
- [ ] **Step 6: Verify the wheel in a clean environment.** In a scratch directory: `python3 -m venv v && v/bin/pip install <path>/dist/mudrelay-0.1.0-py3-none-any.whl && v/bin/mudrelay --version`. Expected: `mudrelay 0.1.0`. Then `RELAY_GAME=127.0.0.1:1 v/bin/mudrelay check`. Expected: exit 1 with `unreachable`.
- [ ] **Step 7:** Delete `dist/`. Commit (`chore: prepare the 0.1.0 release`), push, open the pull request, stop.
- [ ] **Step 8: Hand the maintainer this checklist** in the pull request body. Nothing is tagged until every line is done:
  - the `mudrelay` name is available on PyPI, and a trusted publisher for `StickMUD/mudrelay`, workflow `release.yml`, environment `pypi` is registered;
  - the `pypi` environment exists in the repository settings;
  - acceptance run: a browser client, through nginx or Apache, through `mudrelay` installed from `main`, to a real game that parses the hand-off; telnet and GMCP negotiate; the game shows the client's real address; a plain `ws://` client is refused;
  - any contract flaw found in that run is fixed and merged first;
  - the changelog entry is dated, then `git tag v0.1.0` on `main` and push the tag.
