from django.contrib.auth.models import Group, Permission
from django.test import TestCase
from django.urls import reverse

from accounts.models import Institution
from accounts.tests.factories import create_account


class AccountAdminPermissionTests(TestCase):
    def setUp(self):
        self.organizers_group, _ = Group.objects.get_or_create(name="Organizers")
        self.institution = Institution.objects.create(
            label="University of Science",
            normalized_label="university of science",
            source=Institution.Source.CATALOGUE,
            review_status=Institution.ReviewStatus.VERIFIED,
        )
        self.superuser = create_account(
            email="super@example.com",
            password="strong-password-123",
            is_staff=True,
            is_superuser=True,
        )
        self.non_organizer_staff = create_account(
            email="staff@example.com",
            password="strong-password-123",
            is_staff=True,
        )
        self.organizer_staff = create_account(
            email="organizer@example.com",
            password="strong-password-123",
            is_staff=True,
        )
        self.organizer_staff.groups.add(self.organizers_group)

        perms = Permission.objects.filter(
            codename__in=(
                "view_institution",
                "change_institution",
                "view_user",
                "change_user",
                "view_group",
                "change_group",
            )
        )
        self.non_organizer_staff.user_permissions.set(perms)
        self.organizer_staff.user_permissions.set(perms)

    def test_institution_admin_requires_organizer_staff(self):
        url = reverse("admin:accounts_institution_changelist")

        self.client.force_login(self.non_organizer_staff)
        self.assertEqual(self.client.get(url).status_code, 403)

        self.client.force_login(self.organizer_staff)
        self.assertEqual(self.client.get(url).status_code, 200)

        self.client.force_login(self.superuser)
        self.assertEqual(self.client.get(url).status_code, 200)

    def test_user_and_group_admin_require_active_superuser(self):
        urls = (
            reverse("admin:accounts_user_changelist"),
            reverse("admin:accounts_user_change", args=[self.organizer_staff.pk]),
            reverse("admin:auth_group_changelist"),
            reverse("admin:auth_group_change", args=[self.organizers_group.pk]),
        )
        for user in (self.non_organizer_staff, self.organizer_staff):
            self.client.force_login(user)
            for url in urls:
                with self.subTest(user=user.email, url=url):
                    self.assertEqual(self.client.get(url).status_code, 403)

        self.client.force_login(self.superuser)
        for url in urls:
            with self.subTest(user=self.superuser.email, url=url):
                self.assertEqual(self.client.get(url).status_code, 200)
