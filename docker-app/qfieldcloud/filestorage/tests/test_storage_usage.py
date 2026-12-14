import logging
from io import StringIO

from rest_framework import status
from rest_framework.test import APITransactionTestCase

from qfieldcloud.authentication.models import AuthToken
from qfieldcloud.core.tests.mixins import (
    QfcContentFixtureMixin,
    QfcFilesTestCaseMixin,
)

logging.disable(logging.CRITICAL)


class QfcTestCase(
    QfcContentFixtureMixin, QfcFilesTestCaseMixin, APITransactionTestCase
):
    def setUp(self):
        super().setUp()

        self.t1 = AuthToken.objects.get_or_create(user=self.u1)[0]

    def test_upload_file_succeeds(self):
        self.assertEqual(self.u1.useraccount.storage_used_bytes, 0)

        # 1) first upload of the file
        response = self._upload_file(self.u1, self.p1, "file.name", StringIO("Hello!"))

        self.p1.refresh_from_db()
        self.u1.useraccount.refresh_from_db()

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(self.p1.project_files.count(), 1)
        self.assertEqual(self.p1.get_file("file.name").versions.count(), 1)
        self.assertEqual(self.p1.file_storage_bytes, 6)
        self.assertEqual(self.u1.useraccount.storage_used_bytes, 6)

        # 2) adding a second version
        response = self._upload_file(self.u1, self.p1, "file.name", StringIO("Hello2!"))

        self.p1.refresh_from_db()
        self.u1.useraccount.refresh_from_db()

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(self.p1.project_files.count(), 1)
        self.assertEqual(self.p1.get_file("file.name").versions.count(), 2)
        self.assertEqual(self.p1.file_storage_bytes, 13)
        self.assertEqual(self.u1.useraccount.storage_used_bytes, 13)
