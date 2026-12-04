from collections.abc import Iterable

from rest_framework.exceptions import NotAcceptable
from rest_framework.negotiation import DefaultContentNegotiation
from rest_framework.renderers import BaseRenderer
from rest_framework.request import Request


class RawFileContentNegotiation(DefaultContentNegotiation):
    """Content negotiation for views returning raw files, which never rejects a request because of its `Accept` header.

    Raw file responses (e.g. `FileResponse`, `StreamingHttpResponse` or redirects) bypass DRF renderers,
    so an `Accept` header like `application/geopackage+sqlite3` must not cause `406 Not Acceptable`.
    If no renderer matches, fallback to the first renderer (JSON), which is used for the DRF responses of these views, e.g. errors.
    """

    def select_renderer(
        self,
        request: Request,
        renderers: Iterable[BaseRenderer],
        format_suffix: str | None = None,
    ) -> tuple[BaseRenderer, str]:
        try:
            return super().select_renderer(request, renderers, format_suffix)
        except NotAcceptable:
            renderer = next(iter(renderers))

            return renderer, renderer.media_type
