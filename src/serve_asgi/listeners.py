"""Explicit listener injection and ownership for POSIX socket composition."""

import os
from pathlib import Path
import socket
import stat


class Listener:
    """Own a new Unix path or a duplicate of a caller-owned listening descriptor."""

    def __init__(self, *, path=None, fd=None, mode=0o600):
        if (path is None) == (fd is None):
            raise ValueError("choose exactly one Unix path or inherited descriptor")
        if fd is not None and (type(fd) is not int or fd < 0):
            raise ValueError("fd must be a nonnegative integer")
        if type(mode) is not int or mode < 0 or mode > 0o777:
            raise ValueError("mode must be Unix permission bits")
        self.path = Path(path).absolute() if path is not None else None
        self.fd, self.mode = fd, mode

    async def start(self, loop, protocol, config, **options):
        identity = None
        sock = None
        try:
            if self.path is not None:
                if not hasattr(socket, "AF_UNIX"):
                    raise NotImplementedError("Unix listeners require POSIX sockets")
                sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                # bind refuses existing files, symlinks and sockets; never unlink them.
                sock.bind(str(self.path))
                metadata = self.path.lstat()
                identity = (metadata.st_dev, metadata.st_ino)
                self.path.chmod(self.mode)
                sock.listen(config.limit_concurrency)
            else:
                duplicate = os.dup(self.fd)
                try:
                    sock = socket.socket(fileno=duplicate)
                except BaseException:
                    os.close(duplicate)
                    raise
                address = sock.getsockname()
                bound = bool(address) if sock.family == socket.AF_UNIX else isinstance(address, tuple) and address[1] != 0
                try:
                    sock.getpeername()
                except OSError:
                    connected = False
                else:
                    connected = True
                if sock.family not in (socket.AF_INET, socket.AF_INET6, socket.AF_UNIX) or sock.type != socket.SOCK_STREAM or not bound or connected:
                    raise ValueError("inherited descriptor must be a bound, unconnected stream socket")
            sock.setblocking(False)
            if sock.family == socket.AF_UNIX:
                server = await loop.create_unix_server(protocol, sock=sock, cleanup_socket=False, **options)
            else:
                server = await loop.create_server(protocol, sock=sock, **options)
            return server, lambda: self._cleanup(identity)
        except BaseException:
            if sock is not None:
                sock.close()
            self._cleanup(identity)
            raise

    def _cleanup(self, identity):
        if identity is not None:
            try:
                metadata = self.path.lstat()
                if stat.S_ISSOCK(metadata.st_mode) and (metadata.st_dev, metadata.st_ino) == identity:
                    self.path.unlink()
            except FileNotFoundError:
                pass
