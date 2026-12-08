import itertools
import logging
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.http import HttpResponse
from django.test import RequestFactory
from rest_framework.test import APITransactionTestCase

from qfieldcloud.core import permissions_utils
from qfieldcloud.core.middleware.current_request import (
    CurrentRequestMiddleware,
    RequestCache,
    cache_for_request,
    cache_project_for_request,
    get_current_request,
    get_request_cache,
    set_current_request,
)
from qfieldcloud.core.models import Person
from qfieldcloud.core.tests.utils import setup_subscription_plans
from qfieldcloud.project.models import Project

logging.disable(logging.CRITICAL)


class RequestCacheTestCase(APITransactionTestCase):
    def setUp(self):
        setup_subscription_plans()

        self.request = RequestFactory().get("/")
        self.request.cache = RequestCache()
        set_current_request(self.request)
        self.addCleanup(lambda: set_current_request(None))

    def cache_mock(self, fn, key_fn=None):
        """Decorate a real function delegating to the `fn` mock, as mocks have no `__qualname__`."""

        def delegate(*args, **kwargs):
            return fn(*args, **kwargs)

        # make the key unique per mock, so the decorated functions do not share results
        delegate.__qualname__ = f"delegate_{id(fn)}"

        return cache_for_request(key_fn)(delegate)

    def test_caches_result_for_the_same_arguments(self):
        counter = itertools.count()
        fn = Mock(side_effect=lambda value: next(counter))
        cached_fn = self.cache_mock(fn)

        first = cached_fn(1)

        self.assertEqual(cached_fn(1), first)
        self.assertEqual(fn.call_count, 1)

    def test_calls_function_again_for_different_arguments(self):
        fn = Mock(side_effect=lambda *args, **kwargs: (args, kwargs))
        cached_fn = self.cache_mock(fn)

        self.assertEqual(cached_fn(1), ((1,), {}))
        self.assertEqual(cached_fn(2), ((2,), {}))
        self.assertEqual(cached_fn(1, flag=True), ((1,), {"flag": True}))
        self.assertEqual(fn.call_count, 3)

    def test_caches_none_results(self):
        fn = Mock(return_value=None)
        cached_fn = self.cache_mock(fn)

        self.assertIsNone(cached_fn(1))
        self.assertIsNone(cached_fn(1))
        self.assertEqual(fn.call_count, 1)

    def test_separates_functions_called_with_the_same_arguments(self):
        @cache_for_request()
        def get_first(value):
            return f"first {value}"

        @cache_for_request()
        def get_second(value):
            return f"second {value}"

        self.assertEqual(get_first(1), "first 1")
        self.assertEqual(get_second(1), "second 1")

    def test_does_not_cache_without_current_request(self):
        set_current_request(None)
        fn = Mock(return_value="result")
        cached_fn = self.cache_mock(fn)

        self.assertEqual(cached_fn(1), "result")
        self.assertEqual(cached_fn(1), "result")
        self.assertEqual(fn.call_count, 2)

    def test_does_not_share_results_between_requests(self):
        counter = itertools.count()
        fn = Mock(side_effect=lambda value: next(counter))
        cached_fn = self.cache_mock(fn)

        first = cached_fn(1)

        next_request = RequestFactory().get("/")
        next_request.cache = RequestCache()
        set_current_request(next_request)

        self.assertNotEqual(cached_fn(1), first)
        self.assertEqual(fn.call_count, 2)

    def test_key_fn_shares_results_for_equal_keys(self):
        fn = Mock(side_effect=lambda obj: obj.name)
        cached_fn = self.cache_mock(fn, lambda obj: f"pk={obj.pk}")

        self.assertEqual(cached_fn(SimpleNamespace(pk=1, name="a")), "a")
        self.assertEqual(cached_fn(SimpleNamespace(pk=1, name="b")), "a")
        self.assertEqual(cached_fn(SimpleNamespace(pk=2, name="c")), "c")
        self.assertEqual(fn.call_count, 2)

    def test_cache_key_matches_the_key_used_by_the_decorated_function(self):
        fn = Mock(return_value="computed")
        cached_fn = self.cache_mock(fn, lambda obj: f"pk={obj.pk}")

        key = cached_fn.cache_key(Mock(pk=1))
        get_request_cache().set(key, "stored")

        self.assertEqual(cached_fn(Mock(pk=1)), "stored")
        fn.assert_not_called()

    def test_separates_project_roles_by_skip_invalid(self):
        u1 = Person.objects.create(username="u1")
        project = Project.objects.create(name="p1", owner=u1)

        def project_for_owner_qs(_user, _project, skip_invalid):
            return Mock(first=Mock(return_value=f"skip_invalid={skip_invalid}"))

        with patch.object(
            permissions_utils,
            "_project_for_owner_qs",
            side_effect=project_for_owner_qs,
        ):
            self.assertEqual(
                permissions_utils._project_for_owner(u1, project, False),
                "skip_invalid=False",
            )
            self.assertEqual(
                permissions_utils._project_for_owner(u1, project, True),
                "skip_invalid=True",
            )

    def test_cache_project_for_request_skips_the_project_role_query(self):
        u1 = Person.objects.create(username="u1")
        Project.objects.create(name="p1", owner=u1)
        project = Project.objects.for_user(u1).get(name="p1")
        self.request.user = u1

        cache_project_for_request(self.request, project)

        with self.assertNumQueries(0):
            cached_project = permissions_utils._project_for_owner(u1, project, False)

            self.assertEqual(cached_project, project)
            self.assertEqual(cached_project.user_role, project.user_role)

    def test_cache_project_for_request_only_caches_for_the_request_user(self):
        u1 = Person.objects.create(username="u1")
        u2 = Person.objects.create(username="u2")
        Project.objects.create(name="p1", owner=u1)
        project = Project.objects.for_user(u1).get(name="p1")
        self.request.user = u1

        cache_project_for_request(self.request, project)

        self.assertIsNone(permissions_utils._project_for_owner(u2, project, False))


class CurrentRequestMiddlewareTestCase(APITransactionTestCase):
    def test_attaches_cache_and_current_request_during_the_request(self):
        request = RequestFactory().get("/")
        seen = {}

        def get_response(req):
            seen["request"] = get_current_request()
            seen["cache"] = get_request_cache()
            return HttpResponse()

        CurrentRequestMiddleware(get_response)(request)

        self.assertIs(seen["request"], request)
        self.assertIsInstance(seen["cache"], RequestCache)
        self.assertIs(seen["cache"], request.cache)

    def test_resets_current_request_when_the_view_raises(self):
        request = RequestFactory().get("/")

        def get_response(req):
            raise RuntimeError("boom")

        with self.assertRaises(RuntimeError):
            CurrentRequestMiddleware(get_response)(request)

        self.assertIsNone(get_current_request())

    def test_request_caches_do_not_share_data(self):
        first = RequestCache()
        second = RequestCache()

        first.set("key", "value")

        self.assertIsNone(second.get("key"))
