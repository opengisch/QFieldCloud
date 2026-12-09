import logging
from uuid import uuid4

from constance.test import override_config
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from rest_framework import status
from rest_framework.test import APITestCase

from qfieldcloud.authentication.models import AuthToken
from qfieldcloud.core.exceptions import TagLimitExceededError, TagNameTooLongError
from qfieldcloud.core.models import (
    Organization,
    OrganizationMember,
    Person,
    ProjectCollaborator,
)
from qfieldcloud.core.tests.utils import set_subscription, setup_subscription_plans
from qfieldcloud.project.enums import ProjectCollaboratorRole
from qfieldcloud.project.models import TAG_NAME_MAX_LENGTH, Project, Tag
from qfieldcloud.project.utils.tags_utils import clean_tag_names, set_project_tags

logging.disable(logging.CRITICAL)


class QfcTestCase(APITestCase):
    def setUp(self):
        setup_subscription_plans()

        self.approved_tag = Tag.objects.create(owner=None, name="approved")

        self.user1 = Person.objects.create_user(username="user1", password="abc123")
        self.token1 = AuthToken.objects.get_or_create(user=self.user1)[0]

        self.user2 = Person.objects.create_user(username="user2", password="abc123")
        self.token2 = AuthToken.objects.get_or_create(user=self.user2)[0]

        self.user3 = Person.objects.create_user(username="user3", password="abc123")
        self.token3 = AuthToken.objects.get_or_create(user=self.user3)[0]

        self.project1 = Project.objects.create(name="project1", owner=self.user1)

    def _tag_names(self, project: Project) -> list[str]:
        return list(project.tags.values_list("name", flat=True))

    def test_tag_names_are_unique_per_owner_ignoring_case(self):
        Tag.objects.create(owner=self.user1, name="Survey")

        with self.subTest(
            "Test the database rejects the same name in another case for the same owner"
        ):
            with self.assertRaises(IntegrityError), transaction.atomic():
                Tag.objects.create(owner=self.user1, name="SURVEY")

        with self.subTest("Test the database accepts the same name for another owner"):
            Tag.objects.create(owner=self.user2, name="survey")

            self.assertEqual(Tag.objects.filter(name__iexact="survey").count(), 2)

        with self.subTest(
            "Test the database rejects a second public tag with the same name in another case"
        ):
            with self.assertRaises(IntegrityError), transaction.atomic():
                Tag.objects.create(owner=None, name="APPROVED")

    def test_tag_clean_accepts_public_tags_and_rejects_reserved_names(self):
        with self.subTest("Test clean accepts a tag without an owner"):
            Tag(owner=None, name="pinned").clean()

        with self.subTest("Test clean rejects a private tag named like a public tag"):
            with self.assertRaises(ValidationError) as cm:
                Tag(owner=self.user1, name="Approved").clean()

            self.assertEqual(cm.exception.code, "public_tag_name_reserved")

    def test_clean_tag_names(self):
        with self.subTest(
            "Test `clean_tag_names` collapses whitespace and keeps the case"
        ):
            self.assertEqual(clean_tag_names(["  Field   Survey  "]), ["Field Survey"])

        with self.subTest("Test `clean_tag_names` drops empty names"):
            self.assertEqual(clean_tag_names(["", "   ", "a"]), ["a"])

        with self.subTest(
            "Test `clean_tag_names` keeps the first spelling of duplicates ignoring case"
        ):
            self.assertEqual(
                clean_tag_names(["Survey", "SURVEY", "survey"]), ["Survey"]
            )

        with self.subTest("Test `clean_tag_names` sorts ignoring case"):
            self.assertEqual(clean_tag_names(["b", "A", "c"]), ["A", "b", "c"])

        with self.subTest(
            "Test `clean_tag_names` rejects a name longer than `TAG_NAME_MAX_LENGTH`"
        ):
            with self.assertRaises(TagNameTooLongError):
                clean_tag_names(["x" * (TAG_NAME_MAX_LENGTH + 1)])

        with self.subTest(
            "Test `clean_tag_names` accepts `TAG_NAME_MAX_LENGTH` characters once inner spaces are collapsed"
        ):
            # With one space between them, the two words fill the limit exactly.
            first_word = "x" * 50
            second_word = "y" * (TAG_NAME_MAX_LENGTH - len(first_word) - 1)

            self.assertEqual(
                clean_tag_names([first_word + "   " + second_word]),
                [first_word + " " + second_word],
            )

    def test_set_project_tags_creates_missing_tags_in_project_owner_pool(self):
        organization = Organization.objects.create(
            username="org1", organization_owner=self.user1
        )
        project = Project.objects.create(name="org_project", owner=organization)

        set_project_tags(project, ["Survey", "2026"])

        self.assertEqual(self._tag_names(project), ["2026", "Survey"])
        self.assertEqual(
            list(Tag.objects.private().values_list("owner__username", flat=True)),
            ["org1", "org1"],
        )

    def test_set_project_tags_reuses_existing_tags_ignoring_case(self):
        survey_tag = Tag.objects.create(owner=self.user1, name="Survey")

        set_project_tags(self.project1, ["SURVEY"])

        self.assertEqual(list(self.project1.tags.all()), [survey_tag])
        self.assertEqual(Tag.objects.private().count(), 1)

    def test_set_project_tags_does_not_reuse_another_owner_tag(self):
        other_owner_tag = Tag.objects.create(owner=self.user2, name="survey")

        set_project_tags(self.project1, ["survey"])

        project_tag = self.project1.tags.get()
        self.assertNotEqual(project_tag, other_owner_tag)
        self.assertEqual(project_tag.owner, self.user1)

    def test_set_project_tags_attaches_the_public_tag_for_its_name_in_any_case(self):
        set_project_tags(self.project1, ["Approved"])

        self.assertEqual(list(self.project1.tags.all()), [self.approved_tag])
        self.assertFalse(Tag.objects.private().exists())

    @override_config(MAX_TAGS_PER_PROJECT=2)
    def test_set_project_tags_enforces_the_tag_limit(self):
        with self.subTest("Test the limit accepts as many tags as allowed"):
            set_project_tags(self.project1, ["a", "approved"])

            self.assertEqual(self._tag_names(self.project1), ["a", "approved"])

        with self.subTest(
            "Test the limit counts public tags, rejects one tag too many and keeps the previous tags"
        ):
            with self.assertRaises(TagLimitExceededError):
                set_project_tags(self.project1, ["a", "b", "approved"])

            self.assertEqual(self._tag_names(self.project1), ["a", "approved"])
            self.assertFalse(Tag.objects.filter(name="b").exists())

        with self.subTest("Test `-1` disables the limit `MAX_TAGS_PER_PROJECT`"):
            with override_config(MAX_TAGS_PER_PROJECT=-1):
                set_project_tags(self.project1, ["a", "b", "c"])

            self.assertEqual(self._tag_names(self.project1), ["a", "b", "c"])

    def test_set_project_tags_prunes_removed_tags_no_other_project_uses(self):
        project2 = Project.objects.create(name="project2", owner=self.user1)
        set_project_tags(self.project1, ["only_here", "shared", "approved"])
        set_project_tags(project2, ["shared"])

        set_project_tags(self.project1, [])

        self.assertEqual(self._tag_names(self.project1), [])
        self.assertFalse(Tag.objects.filter(name="only_here").exists())
        self.assertTrue(Tag.objects.filter(name="shared").exists())
        self.assertTrue(Tag.objects.filter(pk=self.approved_tag.pk).exists())

    def test_owner_change_moves_private_tags_to_the_new_owner_pool(self):
        project2 = Project.objects.create(name="project2", owner=self.user1)
        Tag.objects.create(owner=self.user2, name="Only_Here")
        set_project_tags(self.project1, ["only_here", "shared", "approved"])
        set_project_tags(project2, ["shared"])

        self.project1.owner = self.user2
        self.project1.save()

        with self.subTest("Test the project keeps its public tags private tags"):
            self.assertEqual(
                list(self.project1.tags.values_list("name", "owner__username")),
                [("approved", None), ("Only_Here", "user2"), ("shared", "user2")],
            )

        with self.subTest(
            "Test every private tag on the project is owned by the new owner"
        ):
            self.assertEqual(
                list(self.project1.tags.private().values_list("owner", flat=True)),
                [self.user2.pk, self.user2.pk],
            )
            self.assertFalse(self.project1.tags.filter(owner=self.user1).exists())

        with self.subTest(
            "Test the new owner's existing tag is reused ignoring case, not duplicated"
        ):
            self.assertEqual(Tag.objects.filter(owner=self.user2).count(), 2)

        with self.subTest(
            "Test the old owner's tags are deleted unless another project uses them"
        ):
            self.assertEqual(
                list(
                    Tag.objects.filter(owner=self.user1).values_list("name", flat=True)
                ),
                ["shared"],
            )
            self.assertEqual(self._tag_names(project2), ["shared"])

    def test_save_without_owner_change_keeps_private_tags(self):
        set_project_tags(self.project1, ["survey"])

        self.project1.description = "changed"
        self.project1.save()

        self.assertEqual(self._tag_names(self.project1), ["survey"])

    def test_project_delete_prunes_private_tags_no_other_project_uses(self):
        project2 = Project.objects.create(name="project2", owner=self.user1)
        project3 = Project.objects.create(name="project3", owner=self.user1)
        set_project_tags(self.project1, ["only_here", "shared", "approved"])
        set_project_tags(project2, ["shared"])
        set_project_tags(project3, ["bulk_only"])

        with self.subTest(
            "Test deleting a project deletes its unused private tags and keeps the rest"
        ):
            self.project1.delete()

            self.assertEqual(
                list(Tag.objects.values_list("name", flat=True)),
                ["approved", "bulk_only", "shared"],
            )

        with self.subTest(
            "Test deleting a project with a queryset `delete()` also deletes its unused private tags"
        ):
            Project.objects.filter(pk=project3.pk).delete()

            self.assertEqual(
                list(Tag.objects.values_list("name", flat=True)), ["approved", "shared"]
            )

    def test_api_sets_and_returns_tags(self):
        self.client.credentials(HTTP_AUTHORIZATION="Token " + self.token1.key)

        with self.subTest("Test `PATCH` replaces the tags and returns them"):
            response = self.client.patch(
                f"/api/v1/projects/{self.project1.id}/",
                {
                    "tags": [
                        {"name": "Survey"},
                        {"name": " field  work "},
                        {"name": "Approved"},
                    ]
                },
                format="json",
            )

            self.assertEqual(response.status_code, status.HTTP_200_OK)
            self.assertEqual(
                response.json()["tags"],
                [{"name": "approved"}, {"name": "field work"}, {"name": "Survey"}],
            )

        with self.subTest("Test the project list returns the tags"):
            response = self.client.get("/api/v1/projects/")

            self.assertEqual(response.status_code, status.HTTP_200_OK)
            self.assertEqual(
                response.json()[0]["tags"],
                [{"name": "approved"}, {"name": "field work"}, {"name": "Survey"}],
            )

    def test_api_creates_project_with_tags(self):
        self.client.credentials(HTTP_AUTHORIZATION="Token " + self.token1.key)

        response = self.client.post(
            "/api/v1/projects/",
            {"name": "tagged_project", "tags": [{"name": "survey"}]},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.json()["tags"], [{"name": "survey"}])
        self.assertEqual(
            list(Tag.objects.private().values_list("owner__username", flat=True)),
            ["user1"],
        )

    def test_api_rejects_invalid_tags(self):
        self.client.credentials(HTTP_AUTHORIZATION="Token " + self.token1.key)

        with self.subTest(
            "Test the API rejects a tag name longer than `TAG_NAME_MAX_LENGTH`"
        ):
            response = self.client.patch(
                f"/api/v1/projects/{self.project1.id}/",
                {"tags": [{"name": "x" * (TAG_NAME_MAX_LENGTH + 1)}]},
                format="json",
            )

            self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
            self.assertEqual(response.json()["code"], "tag_name_too_long")

        with self.subTest("Test the API rejects more user tags than the limit"):
            with override_config(MAX_TAGS_PER_PROJECT=1):
                response = self.client.patch(
                    f"/api/v1/projects/{self.project1.id}/",
                    {"tags": [{"name": "a"}, {"name": "b"}]},
                    format="json",
                )

            self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
            self.assertEqual(response.json()["code"], "tag_limit_exceeded")
            self.assertEqual(self._tag_names(self.project1), [])

        with self.subTest("Test the API rejects tags sent as a string, not a list"):
            response = self.client.patch(
                f"/api/v1/projects/{self.project1.id}/",
                {"tags": "survey"},
                format="json",
            )

            self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
            self.assertEqual(self._tag_names(self.project1), [])

        with self.subTest("Test the API rejects tags sent as names, not objects"):
            response = self.client.patch(
                f"/api/v1/projects/{self.project1.id}/",
                {"tags": ["survey"]},
                format="json",
            )

            self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
            self.assertEqual(self._tag_names(self.project1), [])

    def test_api_only_owners_admins_and_managers_change_tags(self):
        # Collaborators of a private project only get access within the owner's plan limit.
        set_subscription(self.user1, max_premium_collaborators_per_private_project=-1)
        ProjectCollaborator.objects.create(
            project=self.project1,
            collaborator=self.user2,
            role=ProjectCollaboratorRole.EDITOR,
        )
        ProjectCollaborator.objects.create(
            project=self.project1,
            collaborator=self.user3,
            role=ProjectCollaboratorRole.MANAGER,
        )

        with self.subTest("Test an editor can't change the tags"):
            self.client.credentials(HTTP_AUTHORIZATION="Token " + self.token2.key)
            response = self.client.patch(
                f"/api/v1/projects/{self.project1.id}/",
                {"tags": [{"name": "survey"}]},
                format="json",
            )

            self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
            self.assertEqual(self._tag_names(self.project1), [])

        with self.subTest(
            "Test a manager changes the tags in the project owner's pool"
        ):
            self.client.credentials(HTTP_AUTHORIZATION="Token " + self.token3.key)
            response = self.client.patch(
                f"/api/v1/projects/{self.project1.id}/",
                {"tags": [{"name": "survey"}]},
                format="json",
            )

            self.assertEqual(response.status_code, status.HTTP_200_OK)
            self.assertEqual(self.project1.tags.get().owner, self.user1)

        with self.subTest("Test an editor sees the tags"):
            self.client.credentials(HTTP_AUTHORIZATION="Token " + self.token2.key)
            response = self.client.get(f"/api/v1/projects/{self.project1.id}/")

            self.assertEqual(response.status_code, status.HTTP_200_OK)
            self.assertEqual(response.json()["tags"], [{"name": "survey"}])

    def test_api_account_tags(self):
        organization = Organization.objects.create(
            username="org1", organization_owner=self.user1
        )
        OrganizationMember.objects.create(
            organization=organization,
            member=self.user2,
            role=OrganizationMember.Roles.CREATOR,
        )
        OrganizationMember.objects.create(
            organization=organization,
            member=self.user3,
            role=OrganizationMember.Roles.MEMBER,
        )
        org_project = Project.objects.create(name="org_project", owner=organization)
        set_subscription(organization, max_premium_collaborators_per_private_project=-1)
        ProjectCollaborator.objects.create(
            project=org_project,
            collaborator=self.user3,
            role=ProjectCollaboratorRole.ADMIN,
        )
        Tag.objects.create(owner=self.user1, name="Survey")
        Tag.objects.create(owner=self.user1, name="2026")
        Tag.objects.create(owner=self.user2, name="someone_elses")
        Tag.objects.create(owner=organization, name="org_tag")
        user1_url = "/api/v1/users/user1/tags/"
        org_url = "/api/v1/users/org1/tags/"

        with self.subTest("Test a person gets the public tags and their own tags"):
            self.client.credentials(HTTP_AUTHORIZATION="Token " + self.token1.key)
            response = self.client.get(user1_url)

            self.assertEqual(response.status_code, status.HTTP_200_OK)
            self.assertEqual(
                response.json(),
                [{"name": "2026"}, {"name": "approved"}, {"name": "Survey"}],
            )

        with self.subTest("Test `q` matches the start of the names, ignoring case"):
            self.client.credentials(HTTP_AUTHORIZATION="Token " + self.token1.key)
            response = self.client.get(user1_url, {"q": "SUR"})

            self.assertEqual(response.status_code, status.HTTP_200_OK)
            self.assertEqual(response.json(), [{"name": "Survey"}])

            response = self.client.get(user1_url, {"q": "vey"})

            self.assertEqual(response.status_code, status.HTTP_200_OK)
            self.assertEqual(response.json(), [])

        with self.subTest(
            "Test the API rejects a `q` longer than `TAG_NAME_MAX_LENGTH`"
        ):
            self.client.credentials(HTTP_AUTHORIZATION="Token " + self.token1.key)
            response = self.client.get(
                user1_url, {"q": "x" * (TAG_NAME_MAX_LENGTH + 1)}
            )

            self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

        with self.subTest("Test another person can't list a person's tags"):
            self.client.credentials(HTTP_AUTHORIZATION="Token " + self.token2.key)
            response = self.client.get(user1_url)

            self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

        with self.subTest(
            "Test the organization owner gets the public tags and the organization's tags"
        ):
            self.client.credentials(HTTP_AUTHORIZATION="Token " + self.token1.key)
            response = self.client.get(org_url)

            self.assertEqual(response.status_code, status.HTTP_200_OK)
            self.assertEqual(
                response.json(), [{"name": "approved"}, {"name": "org_tag"}]
            )

        with self.subTest("Test an organization creator lists the tags"):
            self.client.credentials(HTTP_AUTHORIZATION="Token " + self.token2.key)
            response = self.client.get(org_url)

            self.assertEqual(response.status_code, status.HTTP_200_OK)
            self.assertEqual(
                response.json(), [{"name": "approved"}, {"name": "org_tag"}]
            )

        with self.subTest("Test a plain organization member can't list the tags"):
            self.client.credentials(HTTP_AUTHORIZATION="Token " + self.token3.key)
            response = self.client.get(org_url)

            self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

        with self.subTest(
            "Test a project admin lists the tags with the project's `project_id`"
        ):
            self.client.credentials(HTTP_AUTHORIZATION="Token " + self.token3.key)
            response = self.client.get(org_url, {"project_id": org_project.id})

            self.assertEqual(response.status_code, status.HTTP_200_OK)
            self.assertEqual(
                response.json(), [{"name": "approved"}, {"name": "org_tag"}]
            )

        with self.subTest(
            "Test the API returns 404 for a `project_id` of another account"
        ):
            self.client.credentials(HTTP_AUTHORIZATION="Token " + self.token1.key)
            response = self.client.get(org_url, {"project_id": self.project1.id})

            self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

        with self.subTest("Test the API returns 404 for an unknown `project_id`"):
            self.client.credentials(HTTP_AUTHORIZATION="Token " + self.token1.key)
            response = self.client.get(org_url, {"project_id": uuid4()})

            self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

        with self.subTest("Test the API returns 404 for an unknown account"):
            self.client.credentials(HTTP_AUTHORIZATION="Token " + self.token1.key)
            response = self.client.get("/api/v1/users/nobody/tags/")

            self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

        with self.subTest("Test the API returns at most 20 names"):
            # 25 tags from `tag00` to `tag24`, on top of the 3 tags above.
            for number in range(25):
                Tag.objects.create(owner=self.user1, name=f"tag{number:02}")

            self.client.credentials(HTTP_AUTHORIZATION="Token " + self.token1.key)
            response = self.client.get(user1_url)

            self.assertEqual(response.status_code, status.HTTP_200_OK)
            self.assertEqual(len(response.json()), 20)
            self.assertEqual(
                response.json()[:4],
                [
                    {"name": "2026"},
                    {"name": "approved"},
                    {"name": "Survey"},
                    {"name": "tag00"},
                ],
            )
            self.assertEqual(response.json()[-1], {"name": "tag16"})

    def test_api_returns_every_tag_to_everyone_who_sees_the_project(self):
        project = Project.objects.create(
            name="public_project", owner=self.user1, is_public=True
        )
        set_project_tags(project, ["survey", "approved"])
        expected_tags = [{"name": "approved"}, {"name": "survey"}]
        # `user2` has no role on the project, it only sees it because it is public.
        self.client.credentials(HTTP_AUTHORIZATION="Token " + self.token2.key)

        with self.subTest("Test the project detail returns every tag"):
            response = self.client.get(f"/api/v1/projects/{project.id}/")

            self.assertEqual(response.status_code, status.HTTP_200_OK)
            self.assertEqual(response.json()["tags"], expected_tags)

        with self.subTest("Test the project list returns every tag"):
            response = self.client.get("/api/v1/projects/", {"include_public": 1})

            self.assertEqual(response.status_code, status.HTTP_200_OK)
            self.assertEqual(response.json()[0]["tags"], expected_tags)

        with self.subTest("Test the public project list returns every tag"):
            response = self.client.get("/api/v1/projects/public/")

            self.assertEqual(response.status_code, status.HTTP_200_OK)
            self.assertEqual(response.json()[0]["tags"], expected_tags)
