import logging
from io import StringIO

from django.http import FileResponse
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

        self.p1.file_storage = "webdav"
        self.p1.save(update_fields=["file_storage"])

    def test_upload_file_succeeds(self):
        # 1) first upload of the file
        response = self._upload_file(self.u1, self.p1, "file.name", StringIO("Hello!"))

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(self.p1.project_files.count(), 1)
        self.assertEqual(self.p1.get_file("file.name").versions.count(), 1)

        # 2) adding a second version
        response = self._upload_file(self.u1, self.p1, "file.name", StringIO("Hello2!"))

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(self.p1.project_files.count(), 1)
        self.assertEqual(self.p1.get_file("file.name").versions.count(), 2)

    def test_upload_then_download_file_succeeds(self):
        # 1) first upload of the file
        self._upload_file(self.u1, self.p1, "file.name", StringIO("Hello!"))

        # 2) download file
        response = self._download_file(self.u1, self.p1, "file.name")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIsInstance(response, FileResponse)
        self.assertEqual(b"".join(response.streaming_content), b"Hello!")

    def test_upload_then_delete_file_succeeds(self):
        # 1) first upload of the file
        self._upload_file(self.u1, self.p1, "file.name", StringIO("Hello!"))

        # 2) delete file
        response = self._delete_file(self.u1, self.p1, "file.name")

        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)

    def test_upload_then_download_file_with_spaces(self):
        # 1) first upload of the file
        response = self._upload_file(
            self.u1, self.p1, "file name with spaces.txt", StringIO("Hello!")
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(self.p1.project_files.count(), 1)
        self.assertEqual(
            self.p1.get_file("file name with spaces.txt").versions.count(), 1
        )

        # 2) download file
        response = self._download_file(self.u1, self.p1, "file name with spaces.txt")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIsInstance(response, FileResponse)
        self.assertEqual(b"".join(response.streaming_content), b"Hello!")
