import logging
import time

from django.conf import settings
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APITransactionTestCase

from qfieldcloud.core import exceptions
from qfieldcloud.core.models import (
    Person,
    ProjectCollaborator,
)
from qfieldcloud.core.tests.utils import (
    setup_subscription_plans,
)
from qfieldcloud.project.enums import ProjectCollaboratorRole
from qfieldcloud.project.models import (
    Project,
)

logging.disable(logging.CRITICAL)


class QfcTestCase(APITransactionTestCase):
    def setUp(self):
        setup_subscription_plans()

        self.user1 = Person.objects.create_user(username="user1", password="abc123")
        self.user2 = Person.objects.create_user(username="user2", password="abc123")
        self.project = Project.objects.create(
            name="The locked and unlocked project", owner=self.user1
        )

        ProjectCollaborator.objects.create(
            project=self.project,
            collaborator=self.user2,
            role=ProjectCollaboratorRole.EDITOR,
        )

    def test_project_gets_locked(self):
        self.assertFalse(self.project.is_locked())

        self.project.lock(self.user1, is_explicit=False)
        self.project.refresh_from_db()

        self.assertEqual(self.project.lock_acquired_by, self.user1)
        self.assertIsNotNone(self.project.lock_expires_at)
        self.assertGreater(self.project.lock_expires_at, timezone.now())
        self.assertFalse(self.project.lock_is_explicit)
        self.assertTrue(self.project.is_locked())

    def test_project_gets_locked_then_unlocked(self):
        self.project.lock(self.user1, is_explicit=False)
        self.project.refresh_from_db()

        self.assertTrue(self.project.is_locked())

        self.project.unlock()
        self.project.refresh_from_db()

        self.assertIsNone(self.project.lock_acquired_by)
        self.assertIsNone(self.project.lock_expires_at)
        self.assertFalse(self.project.is_locked())

    @override_settings(QFIELDCLOUD_WORKER_TIMEOUT_S=3)
    def test_project_gets_unlocked_after_expiration(self):
        self.project.lock(self.user1, is_explicit=False)
        self.project.refresh_from_db()

        self.assertTrue(self.project.is_locked())

        time.sleep(settings.QFIELDCLOUD_WORKER_TIMEOUT_S + 1)
        self.project.refresh_from_db()

        self.assertFalse(self.project.is_locked())

    def test_delete_lock_owner_unlocks_project(self):
        self.project.lock(self.user2, is_explicit=False)
        self.project.refresh_from_db()

        self.assertTrue(self.project.is_locked())

        self.user2.delete()
        self.project.refresh_from_db()

        self.assertIsNone(self.project.lock_acquired_by)
        self.assertIsNone(self.project.lock_expires_at)
        self.assertFalse(self.project.is_locked())

    def test_same_user_can_lock_a_project_twice(self):
        self.project.lock(self.user1, is_explicit=False)
        self.project.refresh_from_db()

        self.assertTrue(self.project.is_locked())

        first_lock_expires_at = self.project.lock_expires_at

        # user acquiring the lock should be able to lock the project again
        self.project.lock(self.user1, is_explicit=False)
        self.project.refresh_from_db()

        self.assertEqual(self.project.lock_acquired_by, self.user1)
        self.assertIsNotNone(self.project.lock_expires_at)
        self.assertTrue(self.project.is_locked())
        self.assertGreater(self.project.lock_expires_at, first_lock_expires_at)

    def test_can_not_lock_a_project_twice(self):
        self.project.lock(self.user1, is_explicit=False)
        self.project.refresh_from_db()

        self.assertTrue(self.project.is_locked())

        with self.assertRaises(exceptions.ProjectAlreadyLockedError):
            self.project.lock(self.user2, is_explicit=False)
