import logging

from django.test import TransactionTestCase
from django.urls import reverse

from qfieldcloud.core.models import Job, Person, ProcessProjectfileJob
from qfieldcloud.core.tests.mixins import QfcContentFixtureMixin
from qfieldcloud.project.models import Tag

logging.disable(logging.CRITICAL)


class QfcTestCase(QfcContentFixtureMixin, TransactionTestCase):
    def setUp(self):
        super().setUp()

        self.superuser = Person.objects.create_superuser(
            username="superuser", password="secret", email="super@example.com"
        )

    def test_project_admin_run_process_projectfile_job_queues_job_and_redirects(self):
        self.client.force_login(self.superuser)

        resp = self.client.get(
            reverse(
                "admin:project_project_run_process_projectfile_job",
                args=[self.p1.pk],
            )
        )

        self.assertEqual(resp.status_code, 302)
        self.assertEqual(
            resp.url,
            reverse("admin:project_project_change", args=[self.p1.pk]),
        )
        self.assertEqual(
            list(
                ProcessProjectfileJob.objects.filter(project=self.p1).values_list(
                    "status", "triggered_by"
                )
            ),
            [(Job.Status.PENDING, self.u1.pk)],
        )

    def test_project_admin_change_view_renders_files_widget(self):
        self.client.force_login(self.superuser)

        resp = self.client.get(
            reverse("admin:project_project_change", args=[self.p1.pk])
        )

        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'class="qfc-admin-project-files-load-wrapper"')
        # the widget's script finds its buttons by these classes
        self.assertContains(resp, "qfc-admin-projects-files-actions-reload-btn")
        self.assertContains(resp, "qfc-admin-projects-files-actions-info-btn")
        self.assertContains(resp, "qfc-admin-projects-files-actions-download-btn")
        self.assertContains(resp, "qfc-admin-projects-files-actions-delete-btn")

    def test_project_admin_change_view_shows_actions_and_related_links(self):
        self.client.force_login(self.superuser)

        resp = self.client.get(
            reverse("admin:project_project_change", args=[self.p1.pk])
        )

        with self.subTest("Test the change view links to the process projectfile job"):
            self.assertContains(
                resp,
                f'href="{reverse("admin:project_project_run_process_projectfile_job", args=[self.p1.pk])}"',
            )

        jobs_action_url = reverse(
            "admin:project_project_related_jobs", args=[self.p1.pk]
        )
        faulty_deltafiles_action_url = reverse(
            "admin:project_project_related_faulty_deltafiles", args=[self.p1.pk]
        )

        with self.subTest(
            "Test the change view links to the project's jobs and faulty deltafiles"
        ):
            self.assertContains(resp, f'href="{jobs_action_url}"')
            self.assertContains(resp, f'href="{faulty_deltafiles_action_url}"')

        with self.subTest(
            "Test the related actions redirect to the changelists filtered by the project"
        ):
            jobs_resp = self.client.get(jobs_action_url)
            faulty_deltafiles_resp = self.client.get(faulty_deltafiles_action_url)

            self.assertEqual(
                jobs_resp.url,
                f"{reverse('admin:core_job_changelist')}?q={self.p1.pk}",
            )
            self.assertEqual(
                faulty_deltafiles_resp.url,
                f"{reverse('admin:delta_faultydeltafile_changelist')}?q={self.p1.pk}",
            )

    def test_project_tag_admin_add_view(self):
        self.client.force_login(self.superuser)
        resp = self.client.post(
            reverse("admin:project_tag_add"),
            {
                "name": "  Field   Survey  ",
                "owner": "",
            },
        )

        self.assertEqual(resp.status_code, 302)
        self.assertEqual(
            Tag.objects.get(name__iexact="field survey").name, "Field Survey"
        )

    def test_tag_admin_refuses_to_rename_or_delete_the_archived_tag(self):
        archived_tag = Tag.objects.get_or_create(owner=None, name="Archived")[0]
        self.client.force_login(self.superuser)

        with self.subTest("Test the change view shows the archived tag read-only"):
            resp = self.client.get(
                reverse("admin:project_tag_change", args=[archived_tag.pk])
            )

            self.assertEqual(resp.status_code, 200)
            self.assertFalse(resp.context["has_change_permission"])

        with self.subTest("Test the admin refuses to delete the archived tag"):
            resp = self.client.post(
                reverse("admin:project_tag_delete", args=[archived_tag.pk]),
                {"post": "yes"},
            )

            self.assertEqual(resp.status_code, 403)
            self.assertTrue(Tag.objects.filter(pk=archived_tag.pk).exists())
