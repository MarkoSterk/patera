"""
Uvicorn on a background thread, for a program whose main thread belongs to
its window.
"""

from __future__ import annotations

import asyncio
import socket
import sys
import threading
from concurrent.futures import Future
from typing import TYPE_CHECKING, Any, Awaitable, Callable, Coroutine, Optional

from patera.utilities import uvicorn_ws_protocol

from .folders import HOST

if TYPE_CHECKING:
    import uvicorn

#: Seconds the application gets to start.
STARTUP_TIMEOUT = 60.0
#: Seconds the application gets to shut down.
SHUTDOWN_TIMEOUT = 10.0
#: Seconds to wait until the server started or stopped listening.
LISTEN_TIMEOUT = 5.0

MISSING_UVICORN = (
    "Running the application inside a program needs uvicorn: pip install uvicorn. "
    "patera-desktop and patera-mobile install it."
)


def import_uvicorn() -> Any:
    """uvicorn, or an error that says how to install it."""
    try:
        import uvicorn
    except ModuleNotFoundError as error:
        if error.name != "uvicorn":
            raise
        raise RuntimeError(MISSING_UVICORN) from None
    return uvicorn


class BackgroundServer:
    """
    Serves an ASGI application on 127.0.0.1 from a thread of its own.

    The application's startup methods run once, in ``start()``, and its
    shutdown methods once, in ``stop()``. In between, ``pause()`` closes
    the listening socket and ``resume()`` opens it again on the same port,
    as a phone app must do around a stay in the background, without
    touching the application. All of them are called from other threads.
    """

    def __init__(
        self,
        application: Any,
        port: int,
        *,
        host: str = HOST,
        thread_name: str = "patera-server",
    ) -> None:
        self._uvicorn = import_uvicorn()
        self.application = application
        self.host = host
        self.port = port
        self._thread = threading.Thread(target=self._run, name=thread_name, daemon=True)
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._stop: Optional[asyncio.Event] = None
        self._listening_lock: Optional[asyncio.Lock] = None
        #: Set when the application started or failed to.
        self._ready = threading.Event()
        self._started = False
        self._error: Optional[BaseException] = None
        self._state: dict[str, Any] = {}
        # The uvicorn server that accepts connections, with its socket, and
        # the tasks of all of them: a paused one still finishes its requests.
        self._server: Optional["uvicorn.Server"] = None
        self._socket: Optional[socket.socket] = None
        self._serving: set[asyncio.Task[None]] = set()

    # ---- called from other threads --------------------------------------------------

    def start(self, timeout: float = STARTUP_TIMEOUT) -> None:
        """Starts the application and returns when it accepts connections."""
        self._thread.start()
        if not self._ready.wait(timeout):
            raise RuntimeError(
                f"The application did not start within {timeout:g} seconds."
            )
        if not self._started:
            raise RuntimeError("The application stopped while starting.") from (
                self._error
            )

    def stop(self, timeout: float = SHUTDOWN_TIMEOUT) -> None:
        """Lets requests finish, runs the shutdown methods and ends the thread."""
        loop, stop = self._loop, self._stop
        if loop is not None and stop is not None:
            try:
                loop.call_soon_threadsafe(stop.set)
            except RuntimeError:
                pass  # the loop has closed already
        if self._thread.is_alive():
            self._thread.join(timeout=timeout)

    @property
    def running(self) -> bool:
        """Whether the application has started and not stopped."""
        return self._started and self._thread.is_alive()

    def pause(self, timeout: float = LISTEN_TIMEOUT) -> None:
        """
        Stops accepting connections. Requests in progress are finished;
        WebSockets are closed. Returns when the port is closed.
        """
        self._submit(self._close()).result(timeout)

    def resume(self, timeout: float = LISTEN_TIMEOUT) -> None:
        """
        Accepts connections again, on the same port. Raises OSError when
        another program took it. Does nothing when not paused.
        """
        self._submit(self._open()).result(timeout)

    def reopen(self, timeout: float = LISTEN_TIMEOUT) -> None:
        """Replaces the listening socket, for one the system made useless."""
        self.pause(timeout)
        self.resume(timeout)

    def answers(self, timeout: float = 1.0) -> bool:
        """Whether a connection to the port is accepted."""
        try:
            with socket.create_connection((self.host, self.port), timeout=timeout):
                return True
        except OSError:
            return False

    def _submit(self, work: Coroutine[Any, Any, None]) -> "Future[None]":
        if self._loop is None or not self.running:
            work.close()
            raise RuntimeError("The application is not running.")
        return asyncio.run_coroutine_threadsafe(work, self._loop)

    # ---- on the server's thread -----------------------------------------------------

    def _run(self) -> None:
        try:
            loop_factory = self._config().get_loop_factory()
            with asyncio.Runner(loop_factory=loop_factory) as runner:
                runner.run(self._main())
        except BaseException as error:
            self._error = error
        finally:
            self._ready.set()

    async def _main(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._stop = asyncio.Event()
        self._listening_lock = asyncio.Lock()
        lifespan = _Lifespan(self.application, self._state)
        await lifespan.startup()
        try:
            await self._open()
            self._started = True
            self._ready.set()
            await self._stop.wait()
        finally:
            await self._close()
            if self._serving:
                await asyncio.wait(self._serving)
            await lifespan.shutdown()

    def _config(self) -> "uvicorn.Config":
        return self._uvicorn.Config(
            self._with_state,
            interface="asgi3",  # uvicorn takes a bound method for ASGI 2
            host=self.host,
            port=self.port,
            lifespan="off",  # run here, once, however often the port is opened
            ws=uvicorn_ws_protocol(),
            log_config=None,
            access_log=False,
        )

    async def _with_state(self, scope: Any, receive: Any, send: Any) -> None:
        scope["state"] = self._state.copy()
        await self.application(scope, receive, send)

    async def _open(self) -> None:
        assert self._listening_lock is not None
        async with self._listening_lock:
            if self._server is not None:
                return
            listener = _bind(self.host, self.port)
            server = self._uvicorn.Server(self._config())
            task = asyncio.create_task(server.serve(sockets=[listener]))
            self._serving.add(task)
            task.add_done_callback(self._serving.discard)
            while not server.started:
                if task.done():
                    listener.close()
                    task.result()
                    raise RuntimeError("The server stopped while starting.")
                await asyncio.sleep(0.005)
            self._server, self._socket = server, listener

    async def _close(self) -> None:
        assert self._listening_lock is not None
        async with self._listening_lock:
            server, listener = self._server, self._socket
            if server is None or listener is None:
                return
            self._server = self._socket = None
            # The server closes the socket first, then waits for its requests.
            server.should_exit = True
            while listener.fileno() != -1:
                await asyncio.sleep(0.01)


def _bind(host: str, port: int) -> socket.socket:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if sys.platform != "win32":
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((host, port))
    except OSError:
        sock.close()
        raise
    return sock


class _Lifespan:
    """The ASGI lifespan protocol, from the server's side."""

    def __init__(self, application: Any, state: dict[str, Any]) -> None:
        self._application = application
        self._state = state
        self._events: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._answers: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._task: Optional[asyncio.Task[None]] = None

    async def startup(self) -> None:
        application: Callable[..., Awaitable[None]] = self._application
        scope = {
            "type": "lifespan",
            "asgi": {"version": "3.0", "spec_version": "2.0"},
            "state": self._state,
        }

        async def run() -> None:
            await application(scope, self._events.get, self._answers.put)

        self._task = asyncio.create_task(run())
        await self._event("startup")

    async def shutdown(self) -> None:
        # A failure was logged by the application; the program ends anyway.
        try:
            await self._event("shutdown")
        except RuntimeError:
            pass

    async def _event(self, name: str) -> None:
        assert self._task is not None
        self._events.put_nowait({"type": f"lifespan.{name}"})
        answer = asyncio.create_task(self._answers.get())
        await asyncio.wait({answer, self._task}, return_when=asyncio.FIRST_COMPLETED)
        if not answer.done():
            answer.cancel()
            error = None if self._task.cancelled() else self._task.exception()
            raise RuntimeError(f"The application ended during {name}.") from error
        message = answer.result()
        if message["type"] != f"lifespan.{name}.complete":
            raise RuntimeError(message.get("message") or f"The {name} failed.")
