import ast
import re
from pathlib import Path

import django.contrib.auth.password_validation
import django.core.validators
import rest_framework.fields
import rest_framework_simplejwt.serializers
from django.test import SimpleTestCase

SERVER = Path(__file__).resolve().parents[2]
WEB = SERVER.parent / "web/src/lib"
LIBRARIES = (
    django.contrib.auth.password_validation,
    django.core.validators,
    rest_framework.fields,
    rest_framework_simplejwt.serializers,
)


def texts(path):
    """String literals, with implicitly joined ones as one text."""
    return {
        node.value
        for node in ast.walk(ast.parse(path.read_text()))
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    }


class ErrorTranslationTests(SimpleTestCase):
    def test_every_translated_error_still_exists(self):
        """The website looks translations up by the exact English text."""
        source = (WEB / "forms/api-errors.ts").read_text()
        table = re.search(
            r"const TRANSLATIONS\b.*?^};", source, re.DOTALL | re.MULTILINE
        ).group()
        keys = re.findall(r"^\t'(.+)':", table, re.MULTILINE)
        self.assertGreater(len(keys), 20)

        paths = [Path(module.__file__) for module in LIBRARIES]
        for app in ("accounts", "config", "registrations", "tournaments"):
            paths += [p for p in (SERVER / app).rglob("*.py") if "tests" not in p.parts]
        known = set().union(*map(texts, paths))
        client = (WEB / "api/client.ts").read_text()
        for key in keys:
            with self.subTest(key=key):
                # "Player N: " comes before some texts, so a text may only end in the key.
                self.assertTrue(
                    any(text.endswith(key) for text in known) or f"'{key}'" in client,
                    "No error has this text any more. Update api-errors.ts.",
                )
