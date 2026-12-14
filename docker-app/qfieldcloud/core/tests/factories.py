import factory
from factory.django import DjangoModelFactory

from qfieldcloud.core.models import Organization, Person
from qfieldcloud.project.models import Project


class PersonFactory(DjangoModelFactory):
    class Meta:
        model = Person

    username = factory.Sequence(lambda n: f"u{n}")


class OrganizationFactory(DjangoModelFactory):
    class Meta:
        model = Organization

    username = factory.Sequence(lambda n: f"o{n}")
    organization_owner = factory.SubFactory(PersonFactory)


class ProjectFactory(DjangoModelFactory):
    class Meta:
        model = Project

    name = factory.Sequence(lambda n: f"p{n}")
    owner = factory.SubFactory(PersonFactory)
