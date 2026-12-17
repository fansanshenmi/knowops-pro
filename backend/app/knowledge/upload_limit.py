"""Bound multipart parsing itself, including requests without Content-Length."""

from starlette.formparsers import MultiPartException
from starlette.responses import JSONResponse


class UploadLimit:
    def __init__(self, app, maximum: int):
        self.app, self.maximum = app, maximum + 65536

    async def __call__(self, scope, receive, send):
        if (
            scope["type"] != "http"
            or scope["method"] != "POST"
            or not scope["path"].startswith("/api/v1/knowledge/documents")
        ):
            return await self.app(scope, receive, send)
        size = 0
        exceeded = False

        async def bounded_receive():
            nonlocal size, exceeded
            message = await receive()
            size += len(message.get("body", b""))
            if size > self.maximum:
                # MultipartParser closes its spool files when MultiPartException is raised.
                exceeded = True
                raise MultiPartException("Upload request exceeds size limit")
            return message

        headers = dict(scope.get("headers", []))
        try:
            length = int(headers.get(b"content-length", b"0"))
        except ValueError:
            length = self.maximum + 1
        if length > self.maximum:
            return await JSONResponse({"detail": "Upload request exceeds size limit"}, 413)(
                scope, receive, send
            )

        async def bounded_send(message):
            if exceeded and message["type"] == "http.response.start":
                message = {**message, "status": 413}
            await send(message)

        return await self.app(scope, bounded_receive, bounded_send)
