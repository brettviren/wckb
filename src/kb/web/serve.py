"""Running kb web: on a TCP address (a token wanted) or a Unix socket (only its owner may connect)."""

import logging
import os
import secrets as pysecrets
from pathlib import Path

from ..errors import KBError

log = logging.getLogger(__name__)

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 7700
LOOPBACK = {"127.0.0.1", "::1", "localhost"}


def default_socket() -> Path:
    """``$XDG_RUNTIME_DIR/kb/web.sock`` (else under /tmp)."""
    from ..connector import default_socket as browser_socket
    return browser_socket().with_name("web.sock")


def allowed_hosts(host: str, extra=()) -> set[str] | None:
    """The names a Host header may give: this computer's for a loopback address, else any (None) unless
    EXTRA names some."""
    if host in LOOPBACK:
        return LOOPBACK | set(extra)
    if extra:
        return {host, *extra}
    return None


def serve(ctx, host: str = DEFAULT_HOST, port: int = DEFAULT_PORT, socket_path: Path | None = None,
          token: str | None = None, no_token: bool = False, allow_hosts=(), ready=None, theme: str = "auto") -> None:
    """Serve kb web for CTX's store until interrupted.  On a Unix socket (SOCKET_PATH) no token is wanted
    unless TOKEN (a secret spec) is given; on TCP one is (TOKEN's, else a new one), unless NO_TOKEN.
    READY(url) is called once listening, with the address to open (the token in it)."""
    from werkzeug.serving import make_server

    from .. import logs
    from . import create_app
    if not logs.shown(logging.DEBUG):           # a line per request only with --debug
        logging.getLogger("werkzeug").setLevel(logging.WARNING)
    secret = None
    if token:
        from .. import secrets
        secret = secrets.resolve(token)
    elif not no_token and socket_path is None:
        secret = pysecrets.token_urlsafe(24)
    if socket_path is not None:
        path = Path(socket_path).expanduser()
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if path.exists() or path.is_symlink():
            import socket
            probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                probe.connect(str(path))
                raise KBError(f"{path}: a server is listening there already")
            except OSError:
                path.unlink()
            finally:
                probe.close()
        app = create_app(ctx, secret, None, theme)
        old = os.umask(0o177)
        try:
            srv = make_server(f"unix://{path}", 0, app, threaded=True)
        finally:
            os.umask(old)
        where = f"unix:{path}"
        url = f"http://localhost/ (by the socket {path})"
    else:
        if no_token and host not in LOOPBACK:
            raise KBError(f"--no-token on {host}: anyone who reaches it could read the store; give a token")
        app = create_app(ctx, secret, allowed_hosts(host, allow_hosts), theme)
        try:
            srv = make_server(host, port, app, threaded=True)
        except OSError as exc:
            raise KBError(f"cannot listen on {host}:{port}: {exc.strerror or exc}") from None
        port = srv.server_port
        shown = f"[{host}]" if ":" in host else ("localhost" if host == "127.0.0.1" else host)
        where = f"{host}:{port}"
        url = f"http://{shown}:{port}/" + (f"?token={secret}" if secret else "")
    log.info("kb web for %s on %s", ctx.location, where)
    if ready:
        ready(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
        if socket_path is not None:
            Path(socket_path).expanduser().unlink(missing_ok=True)
