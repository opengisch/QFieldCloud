import logging
import random

from django.http import HttpRequest
from django.test.testcases import TransactionTestCase

from qfieldcloud.core.adapters import AccountAdapter
from qfieldcloud.core.tests.mixins import QfcContentFixtureMixin

logging.disable(logging.CRITICAL)


class QfcTestCase(QfcContentFixtureMixin, TransactionTestCase):
    def test_generated_usernames_are_normalized(self):
        random.seed(42)
        expectations = [
            # Bases username on localpart of email plus random 4-digit suffix
            ("john@example.org", "john2824"),
            # Letters are lowercased
            ("JOHN@example.org", "john9928"),
            # Non-ASCII characters are transliterated
            ("fööbär@example.org", "foobar1711"),
            # Special characters are stripped
            ("john.doe@example.org", "johndoe8428"),
            # Almomst all of them...
            ("john.+*?%$/doe@example.org", "johndoe6168"),
            # Except underscores and dashes, which are preserved
            ("john-peter_doe@example.org", "john-peter_doe7543"),
        ]

        adapter = AccountAdapter()

        for email, expected in expectations:
            self.u1.username = ""
            self.u1.email = email
            adapter.populate_username(HttpRequest(), self.u1)
            self.assertEqual(self.u1.username, expected)
