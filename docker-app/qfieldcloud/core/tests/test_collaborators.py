from rest_framework import status
from rest_framework.test import APITransactionTestCase

from qfieldcloud.authentication.models import AuthToken
from qfieldcloud.core.models import (
    Organization,
    OrganizationMember,
    Person,
    ProjectCollaborator,
)
from qfieldcloud.core.tests.mixins import QfcContentFixtureMixin
from qfieldcloud.core.tests.utils import set_subscription
from qfieldcloud.project.enums import ProjectCollaboratorRole
from qfieldcloud.project.models import Project


class QfcTestCase(QfcContentFixtureMixin, APITransactionTestCase):
    def setUp(self):
        super().setUp()

        self.token1 = AuthToken.objects.get_or_create(user=self.u1)[0]

        self.user2 = Person.objects.create_user(username="user2", password="abc123")
        self.token2 = AuthToken.objects.get_or_create(user=self.user2)[0]

    def test_add_collaborator_via_api(self):
        self.client.credentials(HTTP_AUTHORIZATION="Token " + self.token1.key)

        response = self.client.post(
            f"/api/v1/collaborators/{self.p1.id}/",
            {
                "collaborator": "user2",
                "role": "manager",
            },
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

        data = response.json()

        self.assertEqual(data["collaborator"], "user2")
        self.assertEqual(data["role"], "manager")
        self.assertEqual(data["project_id"], str(self.p1.id))

        collaborators = ProjectCollaborator.objects.filter(project=self.p1)

        self.assertEqual(collaborators.count(), 1)

        project_collaborator = collaborators.first()

        self.assertEqual(project_collaborator.collaborator, self.user2)
        self.assertEqual(project_collaborator.role, ProjectCollaboratorRole.MANAGER)

    def test_add_unknown_collaborator_bad_request(self):
        self.client.credentials(HTTP_AUTHORIZATION="Token " + self.token1.key)

        response = self.client.post(
            f"/api/v1/collaborators/{self.p1.id}/",
            {
                "collaborator": "no_such_user",
                "role": "reader",
            },
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def _make_organization(self, collaborator_limit: int = -1) -> Organization:
        """Sets up `o1` (owned by `u1`) with `user2` as a member and a plan that allows `collaborator_limit` collaborators per private project."""
        OrganizationMember.objects.create(organization=self.o1, member=self.user2)
        set_subscription(
            self.o1,
            "org_plan",
            max_premium_collaborators_per_private_project=collaborator_limit,
        )
        self.client.credentials(HTTP_AUTHORIZATION="Token " + self.token1.key)
        return self.o1

    def _add_collaborator(self, project, collaborator, role="reader"):
        """Adds `collaborator` to `project` through the collaborators API and asserts the request was accepted."""
        response = self.client.post(
            f"/api/v1/collaborators/{project.id}/",
            {"collaborator": collaborator.username, "role": role},
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        return response

    def test_add_non_member_to_org_project(self):
        """A non-member can be added to a public org project, but not a private one."""
        organization = self._make_organization()
        outsider = Person.objects.create_user(username="outsider", password="abc123")

        def add_non_org_member(project):
            return self.client.post(
                f"/api/v1/collaborators/{project.id}/",
                {"collaborator": "outsider", "role": "reader"},
            )

        with self.subTest("Test adding a non-organization member to a public project"):
            self.p1.owner = organization
            self.p1.is_public = True
            self.p1.save(update_fields=["owner", "is_public"])
            response = add_non_org_member(self.p1)

            self.assertEqual(response.status_code, status.HTTP_201_CREATED)
            self.assertTrue(
                ProjectCollaborator.objects.filter(
                    project=self.p1, collaborator=outsider
                ).exists()
            )

        with self.subTest("Test adding a non-organization member to a private project"):
            private_project = Project.objects.create(
                name="private_project", owner=organization, is_public=False
            )
            response = add_non_org_member(private_project)

            self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
            self.assertFalse(
                ProjectCollaborator.objects.filter(
                    project=private_project, collaborator=outsider
                ).exists()
            )

    def test_make_public_project_private_with_non_org_member_collaborator_is_forbidden(
        self,
    ):
        """Test that making a public project private is forbidden if it has a non-organization member collaborator."""
        organization = self._make_organization()
        outsider = Person.objects.create_user(username="outsider", password="abc123")
        self.p1.owner = organization
        self.p1.is_public = True
        self.p1.save(update_fields=["owner", "is_public"])
        self._add_collaborator(self.p1, outsider)

        response = self.client.patch(
            f"/api/v1/projects/{self.p1.id}/", {"is_public": False}
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.p1.refresh_from_db()
        self.assertTrue(self.p1.is_public)

    def test_make_public_project_private_over_plan_limit_is_forbidden(self):
        """Test that making a public project private is forbidden if it exceeds the plan's collaborator limit."""
        organization = self._make_organization(collaborator_limit=1)
        member2 = Person.objects.create_user(username="member2", password="abc123")
        OrganizationMember.objects.create(organization=organization, member=member2)
        self.p1.owner = organization
        self.p1.is_public = True
        self.p1.save(update_fields=["owner", "is_public"])
        self._add_collaborator(self.p1, self.user2)
        self._add_collaborator(self.p1, member2)

        response = self.client.patch(
            f"/api/v1/projects/{self.p1.id}/", {"is_public": False}
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.p1.refresh_from_db()
        self.assertTrue(self.p1.is_public)
