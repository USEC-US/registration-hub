from django.test import TestCase

from competitions.forms import NewCompetitionForm
from competitions.models import Competition
from registrations.models import PaymentIntent, Registration
from tournaments.models import TournamentGame


class DivisionNamingTests(TestCase):
    def test_tournament_game_is_called_division(self):
        self.assertEqual(TournamentGame._meta.verbose_name, "division")
        self.assertEqual(TournamentGame._meta.verbose_name_plural, "divisions")

    def test_foreign_keys_to_divisions_are_labelled_division(self):
        for model in (Registration, PaymentIntent, Competition):
            with self.subTest(model=model.__name__):
                self.assertEqual(
                    model._meta.get_field("tournament_game").verbose_name, "division"
                )

    def test_new_competition_form_says_division(self):
        self.assertEqual(
            NewCompetitionForm().fields["tournament_game"].label, "Division"
        )
