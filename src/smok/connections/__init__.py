"""Local, user-owned native coding-agent connections."""

from .errors import NativeConnectionError
from .service import ExternalConnections

__all__ = ["ExternalConnections", "NativeConnectionError"]
