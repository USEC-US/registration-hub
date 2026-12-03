from django.apps import AppConfig


class ConfigConfig(AppConfig):
    name = "config"

    def ready(self):
        import config.checks  # noqa: F401
        from django.contrib import admin

        # Unfold installs its site in its own ready(), which runs before this app's.
        admin.site.index_template = "admin/organizer_index.html"
