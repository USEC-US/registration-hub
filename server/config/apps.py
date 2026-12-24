from django.apps import AppConfig


class ConfigConfig(AppConfig):
    name = "config"

    def ready(self):
        from django.contrib import admin

        import config.checks  # noqa: F401

        # Unfold installs its site in its own ready(), which runs before this app's.
        admin.site.index_template = "admin/organizer_index.html"
        admin.site.login_template = "admin/organizer_login.html"
