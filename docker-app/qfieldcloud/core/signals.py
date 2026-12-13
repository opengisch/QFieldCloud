from axes.signals import user_locked_out
from django.db.models.signals import pre_delete
from django.dispatch import receiver

from qfieldcloud.core.exceptions import TooManyLoginAttemptsError
from qfieldcloud.core.models import Person
from qfieldcloud.project.models import Project


@receiver(user_locked_out)
def raise_permission_denied(*args, **kwargs):
    raise TooManyLoginAttemptsError()


@receiver(pre_delete, sender=Person)
def release_projects_locked_by_person(sender, instance, **kwargs):
    for project in Project.objects.filter(lock_acquired_by=instance):
        project.unlock()
