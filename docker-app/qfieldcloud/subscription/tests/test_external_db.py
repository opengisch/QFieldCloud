import io
import json
from pathlib import Path
from time import sleep

from rest_framework import status
from rest_framework.test import APITransactionTestCase

from qfieldcloud.authentication.models import AuthToken
from qfieldcloud.core.models import Job
from qfieldcloud.core.tests.mixins import QfcContentFixtureMixin
from qfieldcloud.core.tests.utils import get_test_postgis_connection
from qfieldcloud.delta.models import Delta
from qfieldcloud.subscription.models import Plan

DATA_FOLDER = Path(__file__).parent / "data"


class QfcTestCase(QfcContentFixtureMixin, APITransactionTestCase):
    def _login(self, user):
        token = AuthToken.objects.get_or_create(user=user)[0]
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {token}")

    def _wait(self, project, job_type, expected_result=Job.Status.FINISHED):
        # print(f"Waiting for {job_type} status {expected_result}", end="")
        for _ in range(30):
            job = (
                Job.objects.finished()
                .filter(
                    project=project,
                    type=job_type,
                )
                .last()
            )
            if job:
                if job.status == expected_result:
                    # print(" done")
                    break
                else:
                    print(f" got unexpected result ! ({job.status})")
                    print("~~~~~~~~~~~~~~~~~~~~~~")
                    print(job.feedback)
                    print("~~~~~~~~~~~~~~~~~~~~~~")
                    raise Exception("Unexpected result failed !")
            # print(".", end="")
            sleep(1)
        else:
            raise Exception("Processing did no finish, did the worker hang ?")

    def _get_delta_file_with_project_id(self, project, delta_filename):
        """Retrieves a delta json file with the project id replaced by the project.id."""
        with open(delta_filename) as f:
            deltafile = json.load(f)
            deltafile["project"] = str(project.id)
            json_str = json.dumps(deltafile)
            return io.StringIO(json_str)

    def test_is_external_db_supported(self):
        """Test `is_external_db_supported` property of accounts types."""
        self._login(self.u1)

        conn = get_test_postgis_connection()
        conn.cursor().execute("CREATE TABLE point (id integer PRIMARY KEY, name text)")
        conn.commit()

        # Upload the project file and ensure it loaded

        response = self.client.post(
            f"/api/v1/files/{self.p1.id}/project.qgs/",
            {"file": open(DATA_FOLDER / "project_plaintext.qgs", "rb")},
            format="multipart",
        )
        self.assertTrue(status.is_success(response.status_code))
        self._wait(self.p1, Job.Type.PROCESS_PROJECTFILE)

        # TODO @suricactus: check if the process_projectfile job could connect to the postgis layer

        # Ensure we start without delta

        self.assertEqual(Delta.objects.filter(project=self.p1).count(), 0)

        # When external db supported, we can apply deltas

        Plan.objects.all().update(is_external_db_supported=True)
        response = self.client.post(
            f"/api/v1/deltas/{self.p1.id}/",
            {
                "file": self._get_delta_file_with_project_id(
                    self.p1, DATA_FOLDER / "project_plaintext_delta_1.json"
                )
            },
            format="multipart",
        )
        self.assertEqual(Delta.objects.filter(project=self.p1).count(), 1)
        self.assertEqual(
            Delta.objects.filter(project=self.p1).latest("created_at").last_status,
            Delta.Status.PENDING,
        )
        self._wait(self.p1, Job.Type.DELTA_APPLY)
        self.assertEqual(
            Delta.objects.filter(project=self.p1).latest("created_at").last_status,
            Delta.Status.APPLIED,
        )

        # When external db is NOT supported, we can NOT apply deltas

        Plan.objects.all().update(is_external_db_supported=False)
        jobs_count_before = self.p1.jobs.count()
        response = self.client.post(
            f"/api/v1/deltas/{self.p1.id}/",
            {
                "file": self._get_delta_file_with_project_id(
                    self.p1, DATA_FOLDER / "project_plaintext_delta_2.json"
                )
            },
            format="multipart",
        )

        self.assertEqual(Delta.objects.filter(project=self.p1).count(), 2)

        print("-------------------")

        for delta in Delta.objects.filter(project=self.p1):
            print(delta)

        self.assertEqual(
            Delta.objects.filter(project=self.p1).latest("created_at").last_status,
            Delta.Status.PENDING,
        )
        # No Apply Job is created
        self.assertEqual(self.p1.jobs.count(), jobs_count_before)

        # TODO When external db is supported again apply pending deltas
