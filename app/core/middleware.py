"""Limit request bodies before JSON parsing; never cache authenticated API data."""

from starlette.responses import JSONResponse


class BodyLimitMiddleware:
    def __init__(self, app, limit: int):
        self.app = app
        self.limit = limit

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        chunks = []
        size = 0
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            size += len(message.get("body", b""))
            if size > self.limit:
                response = JSONResponse(
                    {"code": "request_too_large", "message": "Request exceeds 2 MB."},
                    status_code=413,
                )
                await response(scope, receive, send)
                return
            chunks.append(message)
            if not message.get("more_body", False):
                break
        messages = iter(chunks)

        async def replay():
            return next(messages, None) or await receive()

        await self.app(scope, replay, send)
