from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import F, Q

from .payment_content import DEFAULT_TRANSFER_TEMPLATE, validate_transfer_template
from .payment_links import validate_club_facebook_url


def validate_whole_amount(value):
    # Bank transfers are in whole dong; a fraction would block every registration.
    if value % 1:
        raise ValidationError("Enter a whole number, without decimals.")


class Game(models.Model):
    name = models.CharField(max_length=100)
    slug = models.SlugField(unique=True)
    is_active = models.BooleanField(default=True)

    def __str__(self) -> str:
        return self.name


class Tournament(models.Model):
    name = models.CharField(max_length=160)
    slug = models.SlugField(unique=True)
    description = models.TextField(blank=True)
    starts_at = models.DateTimeField(null=True, blank=True)
    ends_at = models.DateTimeField(null=True, blank=True)
    location = models.CharField(max_length=255, blank=True)
    is_published = models.BooleanField(default=False)
    cover_image = models.ImageField(
        upload_to="tournaments/covers/",
        null=True,
        blank=True,
    )
    is_featured = models.BooleanField(default=False)
    students_only = models.BooleanField(
        default=False,
        help_text="Require a student ID for every player. Organizers review student eligibility.",
    )
    payment_url = models.URLField(
        "Facebook payment link",
        max_length=500,
        blank=True,
        default="",
        db_default="",
        validators=[validate_club_facebook_url],
        help_text="Optional link to this tournament's Facebook post. Overrides the club-wide payment link.",
    )

    transfer_content_template = models.CharField(
        max_length=300,
        default=DEFAULT_TRANSFER_TEMPLATE,
        validators=[validate_transfer_template],
        help_text="Bank transfer text. The unique payment reference is added in front automatically. Use {participant} for the team tag or solo in-game name, and {tournament_name} for the event name. Accents are removed automatically.",
    )
    transfer_content_limit = models.PositiveSmallIntegerField(
        default=100,
        validators=[MinValueValidator(1), MaxValueValidator(150)],
        help_text="Maximum characters accepted by the receiving bank (default 100, up to 150). Content is never truncated.",
    )

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(starts_at__isnull=True)
                    | Q(ends_at__isnull=True)
                    | Q(starts_at__lt=F("ends_at"))
                ),
                name="tournament_starts_before_ends",
                violation_error_message="The tournament must start before it ends.",
            )
        ]

    def __str__(self) -> str:
        return self.name


class TournamentGame(models.Model):
    tournament = models.ForeignKey(
        Tournament, on_delete=models.CASCADE, related_name="tournament_games"
    )
    game = models.ForeignKey(
        Game, on_delete=models.PROTECT, related_name="tournament_games"
    )
    main_roster_size = models.PositiveSmallIntegerField(
        "main roster size",
        validators=[MinValueValidator(1)],
        help_text="Required number of main players per registration.",
    )
    substitute_limit = models.PositiveSmallIntegerField(
        "maximum substitutes",
        default=0,
        help_text="Optional substitute places; zero means no substitutes.",
    )
    registration_opens_at = models.DateTimeField()
    registration_closes_at = models.DateTimeField()
    registration_capacity = models.PositiveIntegerField(null=True, blank=True)
    fee_amount = models.DecimalField(
        max_digits=12, decimal_places=2, validators=[validate_whole_amount]
    )
    fee_currency = models.CharField(max_length=3, default="VND")

    class Meta:
        verbose_name = "division"
        verbose_name_plural = "divisions"
        constraints = [
            models.UniqueConstraint(
                fields=("tournament", "game"),
                name="unique_tournament_game",
            ),
            models.CheckConstraint(
                condition=Q(main_roster_size__gte=1),
                name="tournament_game_main_roster_positive",
            ),
            models.CheckConstraint(
                condition=Q(substitute_limit__gte=0),
                name="tournament_game_substitute_limit_non_negative",
            ),
            models.CheckConstraint(
                condition=Q(registration_opens_at__lt=F("registration_closes_at")),
                name="tournament_game_registration_window_valid",
                violation_error_message="Registration must open before it closes.",
            ),
            models.CheckConstraint(
                condition=Q(registration_capacity__isnull=True)
                | Q(registration_capacity__gt=0),
                name="tournament_game_capacity_positive_or_null",
                violation_error_message=(
                    "Capacity must be at least 1. Leave it empty for no limit."
                ),
            ),
            models.CheckConstraint(
                condition=Q(fee_amount__gte=0),
                name="tournament_game_fee_non_negative",
                violation_error_message="The fee cannot be negative.",
            ),
        ]

    @property
    def is_individual(self) -> bool:
        return self.main_roster_size == 1 and self.substitute_limit == 0

    @property
    def is_team(self) -> bool:
        return not self.is_individual

    def __str__(self) -> str:
        return f"{self.tournament} / {self.game}"
