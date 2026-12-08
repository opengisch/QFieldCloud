import contextvars
import functools
import logging
from collections import OrderedDict
from collections.abc import Callable
from threading import Lock
from typing import TYPE_CHECKING, Any

from django.core.cache.backends.base import BaseCache
from django.core.cache.backends.locmem import LocMemCache
from django.db import models
from django.http import HttpRequest

# marker for separating args from kwargs (needs to be global)
cache_args_kwargs_marker = object()

# marker for a missing cache entry, as `None` is a valid cached result
cache_missing_marker = object()

current_request = contextvars.ContextVar("Current request")

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from qfieldcloud.core.models import Project


def set_current_request(request: HttpRequest | None) -> contextvars.Token:
    """Binds the request to the current context.

    Args:
        request: Django request object, or `None` to reset

    Returns:
        The token that can be used to reset the context variable.
    """
    logger.debug("Save request in current context")

    return current_request.set(request)


def get_current_request() -> HttpRequest | None:
    """Gets the request from the current context.

    Returns:
        Django request object or `None` if no request is set.
    """
    return current_request.get(None)


def get_request_cache() -> BaseCache | None:
    """Return the current request's cache.

    Returns:
        The cache object associated with the current request, or `None` if no cache is available.
    """
    return getattr(get_current_request(), "cache", None)


def _prepare_cache_key_part(value: Any) -> str:
    """Convert the value into a "<model_name>=<pk>" format if it is a model instance, otherwise just stringify it."""
    if isinstance(value, models.Model):
        return f"{value._meta.model_name}={value.pk}"

    return str(value)


def cache_calculate_key(args: tuple, kwargs: dict[str, Any]) -> str:
    """Calculate the cache key of a function call with args and kwargs.

    Returns:
        str: The calculated key for the function call.
    """
    args_tuple = tuple(map(_prepare_cache_key_part, args))
    kwargs_tuple = tuple(
        # sort the kwargs by name to ensure the cache key stability regardless of the function call kwargs order,
        # and prepare the value for each key
        sorted(zip(kwargs.keys(), map(_prepare_cache_key_part, kwargs.values())))
    )
    # combine `args` with `kwargs`, separated by the `cache_args_kwargs_marker`
    key = args_tuple + (cache_args_kwargs_marker,) + kwargs_tuple

    # return as a string
    return str(key)


def cache_for_request(
    key_fn: Callable[..., str] | None = None,
) -> Callable:
    """Decorator that allows to cache a function call with parameters and its result only for the current request.

    The result is stored in the memory of the current process
    As soon as the request is destroyed, the cache is destroyed.

    Args:
        key_fn: Optional callable receiving the same `args` and `kwargs` as the decorated function and returning the cache key.
            When not set, all `args` and `kwargs` are used to build a cache key.
    """

    def decorator(fn: Callable):
        def cache_key(*args, **kwargs) -> str:
            """Return the request cache key for calling the function with `args` and `kwargs`."""
            if key_fn is None:
                # the function name is part of the key, so different functions called with the same arguments do not share results
                return cache_calculate_key(
                    (fn.__module__, fn.__qualname__, *args), kwargs
                )

            return key_fn(*args, **kwargs)

        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            cache = get_request_cache()

            if not cache:
                # no cache found -> directly execute function without caching
                return fn(*args, **kwargs)

            key = cache_key(*args, **kwargs)

            # cache found -> check if a result is already available for this function call
            result = cache.get(key, cache_missing_marker)

            if result is cache_missing_marker:
                # no result available -> execute function
                result = fn(*args, **kwargs)
                cache.set(key, result, timeout=None)

            return result

        wrapper.cache_key = cache_key  # type: ignore[attr-defined]

        return wrapper

    return decorator


def cache_project_for_request(request: HttpRequest, project: "Project") -> None:
    """Cache the given project for the current request."""
    cache = get_request_cache()

    if not cache:
        return

    if request.user.is_anonymous:
        return

    # imported here to avoid a circular import
    from qfieldcloud.core.permissions_utils import _project_for_owner

    # the projects are expected to come from `Project.objects.for_user(user)`, which does not skip invalid collaborators
    key = _project_for_owner.cache_key(request.user, project, False)
    cache.set(key, project, timeout=None)


class RequestCache(LocMemCache):
    """`RequestCache` is a customized `LocMemCache` which stores its data cache as an instance attribute, rather than a global.

    It's designed to live only as long as the request object that `CurrentRequestMiddleware` attaches it to.
    """

    def __init__(self) -> None:
        # We explicitly do not call `super()` here, because while we want `BaseCache.__init__()` to run, we *don't*
        # want `LocMemCache.__init__()` to run, because that would store our caches in its globals.
        BaseCache.__init__(self, params={})

        self._cache = OrderedDict()
        self._expire_info = {}
        self._lock = Lock()

    def validate_key(self, key: str) -> None:
        # The keys never reach memcached, so skip the memcached compatibility checks,
        # which warn about the spaces in the keys produced by `cache_calculate_key()`.
        pass


class CurrentRequestMiddleware:
    """Saves the current request in the context variable.

    This middleware saves the currently processed request
    in the working context. This allows us to access the
    request everywhere, and don't need to pass it to every
    function.
    """

    def __init__(self, get_response: Callable) -> None:
        self.get_response = get_response

    def __call__(self, request) -> Any:
        set_current_request(request)

        request.cache = RequestCache()

        try:
            response = self.get_response(request)
        finally:
            set_current_request(None)

        return response
