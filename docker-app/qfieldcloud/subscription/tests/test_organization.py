import logging

from django.core.exceptions import NON_FIELD_ERRORS, ValidationError
from django.forms import modelform_factory
from rest_framework.test import APITransactionTestCase

from qfieldcloud.authentication.models import AuthToken
from qfieldcloud.core.models import (
    OrganizationMember,
    Person,
    Team,
)
from qfieldcloud.core.tests.mixins import QfcContentFixtureMixin
from qfieldcloud.core.tests.utils import set_subscription
from qfieldcloud.project.enums import ProjectCollaboratorRole, ProjectRoleOrigins
from qfieldcloud.project.models import Project
from qfieldcloud.subscription.exceptions import ReachedMaxOrganizationMembersError
from qfieldcloud.subscription.models import Subscription

logging.disable(logging.CRITICAL)


class QfcTestCase(QfcContentFixtureMixin, APITransactionTestCase):
    def _login(self, user):
        token = AuthToken.objects.get_or_create(user=user)[0]
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {token}")

    def assertProjectRole(  # noqa: N802
        self,
        project,
        user,
        role: ProjectCollaboratorRole | None = None,
        origin: ProjectRoleOrigins | None = None,
        is_valid: bool = True,
    ):
        """Asserts that user has give role/origin on project."""
        assert (role is None) == (origin is None), (
            "Both role and origin should be either defined or undefined!"
        )

        # Assert user does not have any role
        if role is None:
            with self.assertRaises(Person.DoesNotExist):
                Person.objects.for_project(project).select_related(None).get(pk=user.pk)

            with self.assertRaises(Project.DoesNotExist):
                Project.objects.for_user(user).select_related(None).get(pk=project.pk)

            return

        # Test on Users
        if origin != ProjectRoleOrigins.PUBLIC:
            # The Person.objects.for_project queryset is not symetric to Project.objects.for_user
            # because it does not include users that have a role because the project is public.
            u = Person.objects.for_project(project).get(pk=user.pk)
            self.assertEqual(u.project_role, role)
            self.assertEqual(u.project_role_origin, origin)
            self.assertEqual(u.project_role_is_valid, is_valid)

        # Test on Project
        p = Project.objects.for_user(user).get(pk=project.pk)
        self.assertEqual(p.user_role, role)
        self.assertEqual(p.user_role_origin, origin)
        self.assertEqual(p.user_role_is_valid, is_valid)

    def test_max_premium_collaborators_per_private_project(self):
        u2 = Person.objects.create(username="u2")
        u3 = Person.objects.create(username="u3")
        u4 = Person.objects.create(username="u4")
        u5 = Person.objects.create(username="u5")
        u6 = Person.objects.create(username="u6")
        u7 = Person.objects.create(username="u7")
        u8 = Person.objects.create(username="u8")

        subscription = self.o1.useraccount.current_subscription
        set_subscription(self.o1, is_premium=True)
        subscription.save()
        self.o1.members.create(member=u2, role=OrganizationMember.Roles.ADMIN)
        self.o1.members.create(member=u3, role=OrganizationMember.Roles.MEMBER)
        self.o1.members.create(member=u4, role=OrganizationMember.Roles.MEMBER)
        self.o1.members.create(member=u5, role=OrganizationMember.Roles.MEMBER)
        self.o1.members.create(member=u6, role=OrganizationMember.Roles.MEMBER)
        self.o1.members.create(member=u7, role=OrganizationMember.Roles.MEMBER)
        self.o1.members.create(member=u8, role=OrganizationMember.Roles.MEMBER)

        self.p1.owner = self.o1
        self.p1.save(update_fields=["owner"])

        self.assertProjectRole(
            self.p1,
            self.u1,
            ProjectCollaboratorRole.ADMIN,
            ProjectRoleOrigins.ORGANIZATIONOWNER,
        )
        self.assertProjectRole(
            self.p1,
            u2,
            ProjectCollaboratorRole.ADMIN,
            ProjectRoleOrigins.ORGANIZATIONADMIN,
        )
        self.assertProjectRole(self.p1, u3, None, None)
        self.assertProjectRole(self.p1, u4, None, None)
        self.assertProjectRole(self.p1, u5, None, None)
        self.assertProjectRole(self.p1, u6, None, None)
        self.assertProjectRole(self.p1, u7, None, None)
        self.assertProjectRole(self.p1, u8, None, None)

        # plan.max_premium_collaborators_per_private_project=-1 => add unlimited collaborators
        subscription.regular_plan.max_premium_collaborators_per_private_project = -1
        subscription.regular_plan.save()

        # adding an org admin user as project reader collaborator should not affect their admin rights
        self.p1.collaborators.create(
            collaborator=u2, role=ProjectCollaboratorRole.READER
        )

        self.assertProjectRole(
            self.p1,
            self.u1,
            ProjectCollaboratorRole.ADMIN,
            ProjectRoleOrigins.ORGANIZATIONOWNER,
        )
        self.assertProjectRole(
            self.p1,
            u2,
            ProjectCollaboratorRole.ADMIN,
            ProjectRoleOrigins.ORGANIZATIONADMIN,
        )
        self.assertProjectRole(self.p1, u3, None, None)
        self.assertProjectRole(self.p1, u4, None, None)
        self.assertProjectRole(self.p1, u5, None, None)
        self.assertProjectRole(self.p1, u6, None, None)
        self.assertProjectRole(self.p1, u7, None, None)
        self.assertProjectRole(self.p1, u8, None, None)

        # add collaborators via teams
        t_01 = Team.objects.create(username="@org01/t_01", team_organization=self.o1)
        t_02 = Team.objects.create(username="@org01/t_02", team_organization=self.o1)
        t_03 = Team.objects.create(username="@org01/t_03", team_organization=self.o1)
        t_04 = Team.objects.create(username="@org01/t_04", team_organization=self.o1)
        t_05 = Team.objects.create(username="@org01/t_05", team_organization=self.o1)

        t_01.members.create(member=self.u1)
        t_01.members.create(member=u2)
        t_01.members.create(member=u3)
        t_02.members.create(member=u4)
        t_03.members.create(member=u5)
        t_04.members.create(member=u6)
        t_05.members.create(member=u7)

        self.p1.collaborators.create(
            collaborator=t_01, role=ProjectCollaboratorRole.READER
        )
        self.p1.collaborators.create(
            collaborator=t_02, role=ProjectCollaboratorRole.REPORTER
        )
        self.p1.collaborators.create(
            collaborator=t_03, role=ProjectCollaboratorRole.EDITOR
        )
        self.p1.collaborators.create(
            collaborator=t_04, role=ProjectCollaboratorRole.MANAGER
        )
        self.p1.collaborators.create(
            collaborator=t_05, role=ProjectCollaboratorRole.ADMIN
        )

        self.assertProjectRole(
            self.p1,
            self.u1,
            ProjectCollaboratorRole.ADMIN,
            ProjectRoleOrigins.ORGANIZATIONOWNER,
        )
        self.assertProjectRole(
            self.p1,
            u2,
            ProjectCollaboratorRole.ADMIN,
            ProjectRoleOrigins.ORGANIZATIONADMIN,
        )
        self.assertProjectRole(
            self.p1, u3, ProjectCollaboratorRole.READER, ProjectRoleOrigins.TEAMMEMBER
        )
        self.assertProjectRole(
            self.p1, u4, ProjectCollaboratorRole.REPORTER, ProjectRoleOrigins.TEAMMEMBER
        )
        self.assertProjectRole(
            self.p1, u5, ProjectCollaboratorRole.EDITOR, ProjectRoleOrigins.TEAMMEMBER
        )
        self.assertProjectRole(
            self.p1, u6, ProjectCollaboratorRole.MANAGER, ProjectRoleOrigins.TEAMMEMBER
        )
        self.assertProjectRole(
            self.p1, u7, ProjectCollaboratorRole.ADMIN, ProjectRoleOrigins.TEAMMEMBER
        )
        self.assertProjectRole(self.p1, u8, None, None)

        # add more collaborators
        self.p1.collaborators.create(
            collaborator=u3, role=ProjectCollaboratorRole.READER
        )
        self.p1.collaborators.create(
            collaborator=u4, role=ProjectCollaboratorRole.REPORTER
        )
        self.p1.collaborators.create(
            collaborator=u5, role=ProjectCollaboratorRole.EDITOR
        )
        self.p1.collaborators.create(
            collaborator=u6, role=ProjectCollaboratorRole.MANAGER
        )
        self.p1.collaborators.create(
            collaborator=u7, role=ProjectCollaboratorRole.ADMIN
        )

        self.assertProjectRole(
            self.p1,
            self.u1,
            ProjectCollaboratorRole.ADMIN,
            ProjectRoleOrigins.ORGANIZATIONOWNER,
        )
        self.assertProjectRole(
            self.p1,
            u2,
            ProjectCollaboratorRole.ADMIN,
            ProjectRoleOrigins.ORGANIZATIONADMIN,
        )
        self.assertProjectRole(
            self.p1, u3, ProjectCollaboratorRole.READER, ProjectRoleOrigins.COLLABORATOR
        )
        self.assertProjectRole(
            self.p1,
            u4,
            ProjectCollaboratorRole.REPORTER,
            ProjectRoleOrigins.COLLABORATOR,
        )
        self.assertProjectRole(
            self.p1, u5, ProjectCollaboratorRole.EDITOR, ProjectRoleOrigins.COLLABORATOR
        )
        self.assertProjectRole(
            self.p1,
            u6,
            ProjectCollaboratorRole.MANAGER,
            ProjectRoleOrigins.COLLABORATOR,
        )
        self.assertProjectRole(
            self.p1, u7, ProjectCollaboratorRole.ADMIN, ProjectRoleOrigins.COLLABORATOR
        )
        self.assertProjectRole(self.p1, u8, None, None)

        # plan.max_premium_collaborators_per_private_project=0
        subscription.regular_plan.max_premium_collaborators_per_private_project = 0
        subscription.regular_plan.save()
        self.assertProjectRole(
            self.p1,
            self.u1,
            ProjectCollaboratorRole.ADMIN,
            ProjectRoleOrigins.ORGANIZATIONOWNER,
            False,
        )
        self.assertProjectRole(
            self.p1,
            u2,
            ProjectCollaboratorRole.ADMIN,
            ProjectRoleOrigins.ORGANIZATIONADMIN,
            False,
        )
        self.assertProjectRole(
            self.p1,
            u3,
            ProjectCollaboratorRole.READER,
            ProjectRoleOrigins.COLLABORATOR,
            False,
        )
        self.assertProjectRole(
            self.p1,
            u4,
            ProjectCollaboratorRole.REPORTER,
            ProjectRoleOrigins.COLLABORATOR,
            False,
        )
        self.assertProjectRole(
            self.p1,
            u5,
            ProjectCollaboratorRole.EDITOR,
            ProjectRoleOrigins.COLLABORATOR,
            False,
        )
        self.assertProjectRole(
            self.p1,
            u6,
            ProjectCollaboratorRole.MANAGER,
            ProjectRoleOrigins.COLLABORATOR,
            False,
        )
        self.assertProjectRole(
            self.p1,
            u7,
            ProjectCollaboratorRole.ADMIN,
            ProjectRoleOrigins.COLLABORATOR,
            False,
        )
        self.assertProjectRole(self.p1, u8, None, None)

        # plan.max_premium_collaborators_per_private_project=6
        subscription.regular_plan.max_premium_collaborators_per_private_project = 6
        subscription.regular_plan.save()
        self.assertProjectRole(
            self.p1,
            self.u1,
            ProjectCollaboratorRole.ADMIN,
            ProjectRoleOrigins.ORGANIZATIONOWNER,
            True,
        )
        self.assertProjectRole(
            self.p1,
            u2,
            ProjectCollaboratorRole.ADMIN,
            ProjectRoleOrigins.ORGANIZATIONADMIN,
            True,
        )
        self.assertProjectRole(
            self.p1,
            u3,
            ProjectCollaboratorRole.READER,
            ProjectRoleOrigins.COLLABORATOR,
            True,
        )
        self.assertProjectRole(
            self.p1,
            u4,
            ProjectCollaboratorRole.REPORTER,
            ProjectRoleOrigins.COLLABORATOR,
            True,
        )
        self.assertProjectRole(
            self.p1,
            u5,
            ProjectCollaboratorRole.EDITOR,
            ProjectRoleOrigins.COLLABORATOR,
            True,
        )
        self.assertProjectRole(
            self.p1,
            u6,
            ProjectCollaboratorRole.MANAGER,
            ProjectRoleOrigins.COLLABORATOR,
            True,
        )
        self.assertProjectRole(
            self.p1,
            u7,
            ProjectCollaboratorRole.ADMIN,
            ProjectRoleOrigins.COLLABORATOR,
            True,
        )
        self.assertProjectRole(self.p1, u8, None, None)

        # plan.max_premium_collaborators_per_private_project=6 and is_public=True
        subscription.regular_plan.max_premium_collaborators_per_private_project = 0
        subscription.regular_plan.save()
        self.assertProjectRole(
            self.p1,
            self.u1,
            ProjectCollaboratorRole.ADMIN,
            ProjectRoleOrigins.ORGANIZATIONOWNER,
            False,
        )
        self.assertProjectRole(
            self.p1,
            u2,
            ProjectCollaboratorRole.ADMIN,
            ProjectRoleOrigins.ORGANIZATIONADMIN,
            False,
        )
        self.assertProjectRole(
            self.p1,
            u3,
            ProjectCollaboratorRole.READER,
            ProjectRoleOrigins.COLLABORATOR,
            False,
        )
        self.assertProjectRole(
            self.p1,
            u4,
            ProjectCollaboratorRole.REPORTER,
            ProjectRoleOrigins.COLLABORATOR,
            False,
        )
        self.assertProjectRole(
            self.p1,
            u5,
            ProjectCollaboratorRole.EDITOR,
            ProjectRoleOrigins.COLLABORATOR,
            False,
        )
        self.assertProjectRole(
            self.p1,
            u6,
            ProjectCollaboratorRole.MANAGER,
            ProjectRoleOrigins.COLLABORATOR,
            False,
        )
        self.assertProjectRole(
            self.p1,
            u7,
            ProjectCollaboratorRole.ADMIN,
            ProjectRoleOrigins.COLLABORATOR,
            False,
        )
        self.assertProjectRole(self.p1, u8, None, None)
        self.p1.is_public = True
        self.p1.save()
        self.assertProjectRole(
            self.p1,
            self.u1,
            ProjectCollaboratorRole.ADMIN,
            ProjectRoleOrigins.ORGANIZATIONOWNER,
            True,
        )
        self.assertProjectRole(
            self.p1,
            u2,
            ProjectCollaboratorRole.ADMIN,
            ProjectRoleOrigins.ORGANIZATIONADMIN,
            True,
        )
        self.assertProjectRole(
            self.p1,
            u3,
            ProjectCollaboratorRole.READER,
            ProjectRoleOrigins.COLLABORATOR,
            True,
        )
        self.assertProjectRole(
            self.p1,
            u4,
            ProjectCollaboratorRole.REPORTER,
            ProjectRoleOrigins.COLLABORATOR,
            True,
        )
        self.assertProjectRole(
            self.p1,
            u5,
            ProjectCollaboratorRole.EDITOR,
            ProjectRoleOrigins.COLLABORATOR,
            True,
        )
        self.assertProjectRole(
            self.p1,
            u6,
            ProjectCollaboratorRole.MANAGER,
            ProjectRoleOrigins.COLLABORATOR,
            True,
        )
        self.assertProjectRole(
            self.p1,
            u7,
            ProjectCollaboratorRole.ADMIN,
            ProjectRoleOrigins.COLLABORATOR,
            True,
        )
        self.assertProjectRole(
            self.p1, u8, ProjectCollaboratorRole.READER, ProjectRoleOrigins.PUBLIC, True
        )

    def test_max_organization_members(self):
        """Test quotas."""
        u2 = Person.objects.create(username="u2")
        u3 = Person.objects.create(username="u3")
        u4 = Person.objects.create(username="u4")
        self._login(self.u1)

        # the unlimited plan, we can add as much members as we want
        set_subscription(self.o1, "minus1", max_organization_members=-1)
        OrganizationMember.objects.create(member=u2, organization=self.o1)
        OrganizationMember.objects.create(member=u3, organization=self.o1)

        # the limited plan allows maximum of 1 member, but there are 3 already
        set_subscription(self.o1, "plus1", max_organization_members=1)

        # cannot add a new member
        with self.assertRaisesMessage(
            ValidationError,
            "Cannot add new organization members, the subscription limit of maximum 1 member(s) has been reached.",
        ):
            OrganizationMember.objects.create(member=u4, organization=self.o1)

    def test_max_organization_members_raises_when_adding_new_member_over_limit(self):
        u2 = Person.objects.create(username="u2")
        u3 = Person.objects.create(username="u3")

        set_subscription(self.o1, max_organization_members=2)

        OrganizationMember.objects.create(member=u2, organization=self.o1)

        with self.assertRaisesMessage(
            ValidationError,
            "Cannot add new organization members, the subscription limit of maximum 2 member(s) has been reached.",
        ):
            # Org has already reached member limit of 2:
            # Owner (u1) + one regular member (u2)
            OrganizationMember.objects.create(member=u3, organization=self.o1)

    def test_max_organization_members_allows_editing_existing_member(self):
        u2 = Person.objects.create(username="u2")

        set_subscription(self.o1, max_organization_members=2)

        member = OrganizationMember.objects.create(member=u2, organization=self.o1)

        # Org has already reached member limit of 2, but editing an existing member does not add a new one
        member.role = OrganizationMember.Roles.ADMIN
        member.save()

        member.refresh_from_db()
        self.assertEqual(member.role, OrganizationMember.Roles.ADMIN)

    def test_max_organization_members_is_a_form_error_when_adding_new_member_over_limit(
        self,
    ):
        """The admin inline validates members with a model form, which must show the error instead of crashing."""
        u2 = Person.objects.create(username="u2")
        u3 = Person.objects.create(username="u3")

        set_subscription(self.o1, max_organization_members=2)

        OrganizationMember.objects.create(member=u2, organization=self.o1)

        form_class = modelform_factory(
            OrganizationMember, fields=("organization", "member", "role")
        )
        form = form_class(
            data={
                "organization": self.o1.pk,
                "member": u3.pk,
                "role": OrganizationMember.Roles.MEMBER,
            }
        )

        self.assertFalse(form.is_valid())
        self.assertTrue(
            form.has_error(NON_FIELD_ERRORS, ReachedMaxOrganizationMembersError.code)
        )

    def test_transfer_ownership_of_organization_preserves_subscription(self):
        user2 = Person.objects.create_user(username="user2")

        OrganizationMember.objects.create(
            organization=self.o1,
            member=user2,
            role=OrganizationMember.Roles.ADMIN,
        )

        subscription = self.o1.useraccount.current_subscription
        status_before = subscription.status
        active_until_before = subscription.active_until

        self.o1.organization_owner = user2
        self.o1.save()

        subscription.refresh_from_db()
        self.assertEqual(subscription.status, status_before)
        self.assertEqual(subscription.active_until, active_until_before)

    def test_subscription_management_transfers_to_new_owner_of_organization(self):
        user2 = Person.objects.create_user(username="user2")
        OrganizationMember.objects.create(
            organization=self.o1,
            member=user2,
            role=OrganizationMember.Roles.ADMIN,
        )

        org_subscription_pk = self.o1.useraccount.current_subscription.pk

        def manages(user):
            return (
                Subscription.objects.managed_by(user.pk)
                .filter(pk=org_subscription_pk)
                .exists()
            )

        # before transfer: u1 manages the org subscription, user2 doesn't
        self.assertTrue(manages(self.u1))
        self.assertFalse(manages(user2))

        self.o1.organization_owner = user2
        self.o1.save()

        # after transfer: user2 manages the org subscription, u1 doesn't
        self.assertFalse(manages(self.u1))
        self.assertTrue(manages(user2))
