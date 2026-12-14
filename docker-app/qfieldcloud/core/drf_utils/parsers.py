from rest_framework import parsers
from rest_framework.exceptions import ParseError


class ObjectJSONParser(parsers.JSONParser):
    """JSON parser that accepts only a JSON object as value.

    No API endpoint takes a JSON array.
    Views read `request.data` with `dict` methods, so a `list` body used to crash with a 500.
    This returns a 400.
    """

    def parse(self, stream, media_type=None, parser_context=None):
        data = super().parse(stream, media_type, parser_context)

        if not isinstance(data, dict):
            raise ParseError("The request body must be a JSON object.")

        return data
