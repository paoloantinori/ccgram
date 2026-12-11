"""Compatibility shim: the transport lives in ``jsonrpc_socket`` (shared with hc)."""

from .jsonrpc_socket import (
    MAX_FRAME_BYTES,
    SocketRpcError,
    request,
    request_sync,
)

HerdrSocketError = SocketRpcError

__all__ = [
    "MAX_FRAME_BYTES",
    "HerdrSocketError",
    "SocketRpcError",
    "request",
    "request_sync",
]
