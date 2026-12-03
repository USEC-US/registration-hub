from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import F, Q


def default_tiebreaks():
    return ["HEAD_TO_HEAD", "GAME_DIFFERENCE", "GAMES_WON"]


class Competition(models.Model):
    tournament_game = models.OneToOneField(
        "tournaments.TournamentGame",
        on_delete=models.PROTECT,
        related_name="competition",
        verbose_name="division",
    )
    revision = models.PositiveBigIntegerField(default=0)
    ended_at = models.DateTimeField(null=True, blank=True, editable=False)
    ended_stage = models.ForeignKey(
        "Stage",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="ended_competitions",
        editable=False,
    )
    ended_champion = models.ForeignKey(
        "CompetitionEntrant",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="awarded_competitions",
        editable=False,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(ended_at__isnull=True, ended_stage__isnull=True)
                | Q(ended_at__isnull=False, ended_stage__isnull=False),
                name="competition_ending_pair",
            ),
            models.CheckConstraint(
                condition=Q(ended_champion__isnull=True) | Q(ended_at__isnull=False),
                name="competition_champion_requires_ending",
            ),
        ]

    def __str__(self) -> str:
        return f"Competition for {self.tournament_game}"


class CompetitionEntrant(models.Model):
    class Status(models.TextChoices):
        ACTIVE = "ACTIVE", "Active"
        WITHDRAWN = "WITHDRAWN", "Withdrawn"
        DISQUALIFIED = "DISQUALIFIED", "Disqualified"

    competition = models.ForeignKey(
        Competition, on_delete=models.PROTECT, related_name="entrants"
    )
    registration = models.ForeignKey(
        "registrations.Registration",
        on_delete=models.PROTECT,
        related_name="competition_entries",
    )
    display_name = models.CharField(max_length=100)
    display_tag = models.CharField(max_length=64, blank=True)
    status = models.CharField(
        max_length=16, choices=Status.choices, default=Status.ACTIVE
    )
    selected_at = models.DateTimeField(auto_now_add=True)
    is_selected = models.BooleanField(default=True)
    removal_change = models.ForeignKey(
        "ChangeSet",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="removed_entrants",
        editable=False,
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("competition", "registration"),
                name="unique_competition_registration",
            )
        ]

    def __str__(self) -> str:
        return self.display_name


class Stage(models.Model):
    class Format(models.TextChoices):
        SINGLE_ELIMINATION = "SINGLE_ELIMINATION", "Single elimination"
        DOUBLE_ELIMINATION = "DOUBLE_ELIMINATION", "Double elimination"
        ROUND_ROBIN = "ROUND_ROBIN", "Round robin"
        SWISS_FIXED = "SWISS_FIXED", "Swiss (fixed rounds)"
        SWISS_THRESHOLD = "SWISS_THRESHOLD", "Swiss (win/loss thresholds)"
        TFT = "TFT", "Teamfight Tactics"

    class SeriesMode(models.TextChoices):
        BEST_OF = "BEST_OF", "Best of"
        FIXED_GAMES = "FIXED_GAMES", "Fixed games"

    class GrandFinalPolicy(models.TextChoices):
        RESET = "RESET", "Reset"
        NO_RESET = "NO_RESET", "No reset"

    class TftPlacementMethod(models.TextChoices):
        SNAKE = "SNAKE", "Snake"
        STACKED = "STACKED", "Stacked"

    class TftAdvancementMode(models.TextChoices):
        OVERALL = "OVERALL", "Overall standings"
        PER_LOBBY = "PER_LOBBY", "Top per lobby"

    class TftTiebreakPreset(models.TextChoices):
        SIMPLE = "SIMPLE", "Simple"
        RIOT = "RIOT", "Riot"

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Draft"
        READY = "READY", "Ready"
        IN_PROGRESS = "IN_PROGRESS", "In progress"
        AWAITING = "AWAITING", "Awaiting resolution"
        COMPLETE = "COMPLETE", "Complete"

    competition = models.ForeignKey(
        Competition, on_delete=models.PROTECT, related_name="stages"
    )
    sequence = models.PositiveSmallIntegerField(validators=[MinValueValidator(1)])
    name = models.CharField(max_length=100)
    format = models.CharField(max_length=24, choices=Format.choices)
    grand_final_policy = models.CharField(
        max_length=8, choices=GrandFinalPolicy.choices, blank=True, default=""
    )
    series_mode = models.CharField(max_length=16, choices=SeriesMode.choices)
    default_series_length = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(1)]
    )
    round_robin_meetings = models.PositiveSmallIntegerField(default=1)
    win_points = models.DecimalField(max_digits=10, decimal_places=2, default=3)
    draw_points = models.DecimalField(max_digits=10, decimal_places=2, default=1)
    loss_points = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    tiebreaks = models.JSONField(default=default_tiebreaks)
    advancement_count = models.PositiveSmallIntegerField(null=True, blank=True)
    swiss_round_count = models.PositiveSmallIntegerField(null=True, blank=True)
    swiss_win_target = models.PositiveSmallIntegerField(null=True, blank=True)
    swiss_loss_limit = models.PositiveSmallIntegerField(null=True, blank=True)
    tft_game_count = models.PositiveSmallIntegerField(null=True, blank=True)
    tft_reseed_interval = models.PositiveSmallIntegerField(null=True, blank=True)
    tft_placement_method = models.CharField(
        max_length=8, choices=TftPlacementMethod.choices, blank=True, default=""
    )
    tft_points = models.JSONField(null=True, blank=True)
    tft_advancement_mode = models.CharField(
        max_length=10, choices=TftAdvancementMode.choices, blank=True, default=""
    )
    tft_tiebreak_preset = models.CharField(
        max_length=8, choices=TftTiebreakPreset.choices, blank=True, default=""
    )
    tft_carry_points = models.BooleanField(default=False)
    tft_checkmate_threshold = models.PositiveSmallIntegerField(null=True, blank=True)
    status = models.CharField(
        max_length=16, choices=Status.choices, default=Status.DRAFT
    )
    champion = models.ForeignKey(
        CompetitionEntrant,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="championships",
    )
    completed_without_champion = models.BooleanField(default=False)
    published_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("sequence", "pk")
        constraints = [
            models.CheckConstraint(
                condition=Q(advancement_count__isnull=True)
                | Q(
                    format__in=("SINGLE_ELIMINATION", "DOUBLE_ELIMINATION"),
                    advancement_count__gte=1,
                )
                | Q(
                    format="SWISS_FIXED",
                    advancement_count__gte=2,
                    advancement_count__lte=256,
                )
                | Q(
                    format="TFT",
                    advancement_count__gte=1,
                    advancement_count__lte=1024,
                ),
                name="stage_valid_advancement",
            ),
            models.CheckConstraint(
                condition=Q(swiss_round_count__isnull=True)
                | Q(
                    format="SWISS_FIXED",
                    swiss_round_count__gte=1,
                    swiss_round_count__lte=64,
                ),
                name="stage_swiss_round_count",
            ),
            models.CheckConstraint(
                condition=Q(swiss_win_target__isnull=True)
                | Q(
                    format="SWISS_THRESHOLD",
                    swiss_win_target__gte=1,
                    swiss_win_target__lte=64,
                ),
                name="stage_swiss_win_target",
            ),
            models.CheckConstraint(
                condition=Q(swiss_loss_limit__isnull=True)
                | Q(
                    format="SWISS_THRESHOLD",
                    swiss_loss_limit__gte=1,
                    swiss_loss_limit__lte=64,
                ),
                name="stage_swiss_loss_limit",
            ),
            models.CheckConstraint(
                condition=Q(swiss_win_target__isnull=True)
                | Q(swiss_loss_limit__isnull=True)
                | Q(swiss_win_target__lte=65 - F("swiss_loss_limit")),
                name="stage_swiss_threshold_ceiling",
            ),
            models.UniqueConstraint(
                fields=("competition", "sequence"),
                name="unique_competition_stage_sequence",
            ),
            models.CheckConstraint(
                condition=Q(default_series_length__gte=1),
                name="stage_series_length_positive",
            ),
            models.CheckConstraint(
                condition=Q(round_robin_meetings__in=(1, 2)), name="stage_rr_meetings"
            ),
            models.CheckConstraint(
                condition=Q(
                    win_points__gt=F("draw_points"),
                    draw_points__gte=F("loss_points"),
                    loss_points__gte=0,
                ),
                name="stage_point_order",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        format="DOUBLE_ELIMINATION",
                        grand_final_policy__in=("RESET", "NO_RESET"),
                    )
                    | (~Q(format="DOUBLE_ELIMINATION") & Q(grand_final_policy=""))
                ),
                name="stage_grand_final_policy_matches_format",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        format="TFT",
                        tft_game_count__isnull=False,
                        tft_game_count__gte=1,
                        tft_game_count__lte=20,
                        tft_placement_method__in=("SNAKE", "STACKED"),
                        tft_points__isnull=False,
                        tft_advancement_mode__in=("", "OVERALL", "PER_LOBBY"),
                    )
                    | (
                        ~Q(format="TFT")
                        & Q(
                            tft_game_count__isnull=True,
                            tft_reseed_interval__isnull=True,
                            tft_placement_method="",
                            tft_points__isnull=True,
                            tft_advancement_mode="",
                        )
                    )
                ),
                name="stage_tft_fields_only_tft",
            ),
            models.CheckConstraint(
                condition=Q(tft_reseed_interval__isnull=True)
                | Q(
                    tft_reseed_interval__gte=1,
                    tft_reseed_interval__lt=F("tft_game_count"),
                ),
                name="stage_tft_reseed",
            ),
            models.CheckConstraint(
                condition=~Q(tft_advancement_mode="PER_LOBBY")
                | Q(
                    tft_reseed_interval__isnull=True,
                    advancement_count__isnull=False,
                    advancement_count__gte=1,
                    advancement_count__lte=5,
                ),
                name="stage_tft_per_lobby",
            ),
            models.CheckConstraint(
                condition=(
                    Q(format="TFT", tft_tiebreak_preset__in=("SIMPLE", "RIOT"))
                    | (
                        ~Q(format="TFT")
                        & Q(tft_tiebreak_preset="", tft_carry_points=False)
                    )
                )
                & (Q(tft_carry_points=False) | Q(sequence__gte=2)),
                name="stage_tft_preset_and_carry",
            ),
            models.CheckConstraint(
                condition=Q(tft_checkmate_threshold__isnull=True)
                | Q(
                    format="TFT",
                    tft_checkmate_threshold__gte=1,
                    tft_reseed_interval__isnull=True,
                    tft_advancement_mode="",
                ),
                name="stage_tft_checkmate",
            ),
        ]

    def __str__(self) -> str:
        return self.name


# Values every non-TFT stage must hold (see the stage_tft_* constraints).
NON_TFT_STAGE_FIELDS = {
    "tft_game_count": None,
    "tft_reseed_interval": None,
    "tft_placement_method": "",
    "tft_points": None,
    "tft_advancement_mode": "",
    "tft_tiebreak_preset": "",
    "tft_carry_points": False,
    "tft_checkmate_threshold": None,
}


class StageGroupPlan(models.Model):
    stage = models.ForeignKey(
        Stage, on_delete=models.CASCADE, related_name="group_plans"
    )
    number = models.PositiveSmallIntegerField(validators=[MinValueValidator(1)])
    name = models.CharField(max_length=100)
    size = models.PositiveSmallIntegerField(
        null=True, blank=True, validators=[MinValueValidator(2)]
    )
    qualifying_places = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(1)]
    )

    class Meta:
        ordering = ("number", "pk")
        constraints = [
            models.UniqueConstraint(
                fields=("stage", "number"), name="unique_stage_group_plan_number"
            ),
            models.UniqueConstraint(
                fields=("stage", "name"), name="unique_stage_group_plan_name"
            ),
            models.CheckConstraint(
                condition=Q(
                    number__gte=1, qualifying_places__gte=1, qualifying_places__lte=256
                )
                & (
                    Q(size__isnull=True)
                    | Q(size__gte=2, size__lte=256, qualifying_places__lte=F("size"))
                ),
                name="group_plan_valid_partition",
            ),
        ]


class StageDraw(models.Model):
    class State(models.TextChoices):
        DRAFT = "DRAFT", "Draft"
        PUBLISHED = "PUBLISHED", "Published"
        SUPERSEDED = "SUPERSEDED", "Superseded"

    stage = models.ForeignKey(Stage, on_delete=models.PROTECT, related_name="draws")
    source_draw = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="destination_draws",
    )
    source_fingerprint = models.CharField(max_length=64, blank=True, default="")
    version = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    state = models.CharField(max_length=16, choices=State.choices, default=State.DRAFT)
    randomized = models.BooleanField(default=False)
    swiss_round_limit = models.PositiveSmallIntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    published_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("version", "pk")
        constraints = [
            models.CheckConstraint(
                condition=Q(swiss_round_limit__isnull=True)
                | Q(swiss_round_limit__gte=1, swiss_round_limit__lte=64),
                name="draw_swiss_round_limit",
            ),
            models.CheckConstraint(
                condition=Q(source_draw__isnull=True, source_fingerprint="")
                | (Q(source_draw__isnull=False) & ~Q(source_fingerprint="")),
                name="draw_source_fingerprint_pair",
            ),
            models.CheckConstraint(
                condition=~Q(source_draw=F("pk")), name="draw_source_not_self"
            ),
            models.UniqueConstraint(
                fields=("stage", "version"), name="unique_stage_draw_version"
            ),
            models.UniqueConstraint(
                fields=("stage",),
                condition=~Q(state="SUPERSEDED"),
                name="one_current_stage_draw",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.stage} draw v{self.version}"


class StageGroup(models.Model):
    draw = models.ForeignKey(StageDraw, on_delete=models.PROTECT, related_name="groups")
    number = models.PositiveSmallIntegerField(validators=[MinValueValidator(1)])
    name = models.CharField(max_length=100)
    qualifying_places = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(1)]
    )

    class Meta:
        ordering = ("number", "pk")
        constraints = [
            models.UniqueConstraint(
                fields=("draw", "number"), name="unique_draw_group"
            ),
            models.CheckConstraint(
                condition=Q(number__gte=1, qualifying_places__gte=1),
                name="group_positive_places",
            ),
        ]

    def __str__(self):
        return self.name


class StageEntry(models.Model):
    draw = models.ForeignKey(
        StageDraw, on_delete=models.PROTECT, related_name="entries"
    )
    entrant = models.ForeignKey(
        CompetitionEntrant, on_delete=models.PROTECT, related_name="stage_entries"
    )
    seed = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    group = models.ForeignKey(
        StageGroup,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="entries",
    )
    source_entry = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="advanced_entries",
    )

    class Meta:
        ordering = ("seed", "pk")
        constraints = [
            models.UniqueConstraint(
                fields=("draw", "entrant"), name="unique_draw_entrant"
            ),
            models.UniqueConstraint(fields=("draw", "seed"), name="unique_draw_seed"),
        ]

    def __str__(self) -> str:
        return f"#{self.seed} {self.entrant}"


class LobbyRotation(models.Model):
    class State(models.TextChoices):
        DRAFT = "DRAFT", "Draft"
        PUBLISHED = "PUBLISHED", "Published"
        SUPERSEDED = "SUPERSEDED", "Superseded"

    draw = models.ForeignKey(
        StageDraw, on_delete=models.PROTECT, related_name="rotations"
    )
    number = models.PositiveSmallIntegerField(validators=[MinValueValidator(1)])
    first_game = models.PositiveSmallIntegerField(validators=[MinValueValidator(1)])
    last_game = models.PositiveSmallIntegerField(validators=[MinValueValidator(1)])
    version = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    state = models.CharField(max_length=16, choices=State.choices, default=State.DRAFT)
    placement_method = models.CharField(
        max_length=8, choices=Stage.TftPlacementMethod.choices
    )
    source_fingerprint = models.CharField(max_length=64, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    published_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("number", "version", "pk")
        constraints = [
            models.UniqueConstraint(
                fields=("draw", "number"),
                condition=~Q(state="SUPERSEDED"),
                name="one_current_lobby_rotation",
            ),
            models.CheckConstraint(
                condition=Q(number__gte=1, first_game__gte=1, version__gte=1)
                & Q(last_game__gte=F("first_game")),
                name="lobby_rotation_game_range",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.draw} rotation {self.number} v{self.version}"


class Lobby(models.Model):
    rotation = models.ForeignKey(
        LobbyRotation, on_delete=models.PROTECT, related_name="lobbies"
    )
    number = models.PositiveSmallIntegerField(validators=[MinValueValidator(1)])
    size_at_generation = models.PositiveSmallIntegerField()

    class Meta:
        ordering = ("number", "pk")
        constraints = [
            models.UniqueConstraint(
                fields=("rotation", "number"), name="unique_rotation_lobby"
            ),
            models.CheckConstraint(
                condition=Q(number__gte=1)
                & Q(size_at_generation__gte=6, size_at_generation__lte=8),
                name="lobby_size_range",
            ),
        ]

    def __str__(self) -> str:
        return f"Lobby {self.number}"


class LobbySeat(models.Model):
    lobby = models.ForeignKey(Lobby, on_delete=models.PROTECT, related_name="seats")
    entry = models.ForeignKey(
        StageEntry, on_delete=models.PROTECT, related_name="lobby_seats"
    )
    # Denormalised from lobby.rotation so the partial uniques can be per rotation.
    rotation = models.ForeignKey(
        LobbyRotation, on_delete=models.PROTECT, related_name="seats"
    )
    seed = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    vacated_at = models.DateTimeField(null=True, blank=True)
    moved_from = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="moved_to",
    )

    class Meta:
        ordering = ("seed", "pk")
        constraints = [
            models.UniqueConstraint(
                fields=("rotation", "entry"),
                condition=Q(vacated_at__isnull=True),
                name="unique_active_seat_per_rotation_entry",
            ),
            models.UniqueConstraint(
                fields=("rotation", "seed"),
                condition=Q(vacated_at__isnull=True),
                name="unique_active_seat_per_rotation_seed",
            ),
        ]

    def __str__(self) -> str:
        return f"#{self.seed} {self.entry}"


class LobbyGame(models.Model):
    lobby = models.ForeignKey(Lobby, on_delete=models.PROTECT, related_name="games")
    number = models.PositiveSmallIntegerField(validators=[MinValueValidator(1)])
    recorded_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("number", "pk")
        constraints = [
            models.UniqueConstraint(
                fields=("lobby", "number"), name="unique_lobby_game_number"
            ),
            models.CheckConstraint(
                condition=Q(number__gte=1), name="lobby_game_positive_number"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.lobby} game {self.number}"


class GamePlacement(models.Model):
    game = models.ForeignKey(
        LobbyGame, on_delete=models.PROTECT, related_name="placements"
    )
    seat = models.ForeignKey(
        LobbySeat, on_delete=models.PROTECT, related_name="placements"
    )
    in_game_placement = models.PositiveSmallIntegerField()

    class Meta:
        ordering = ("in_game_placement", "pk")
        constraints = [
            models.UniqueConstraint(
                fields=("game", "seat"), name="unique_game_placement_seat"
            ),
            models.UniqueConstraint(
                fields=("game", "in_game_placement"),
                name="unique_game_placement_place",
            ),
            models.CheckConstraint(
                condition=Q(in_game_placement__gte=1, in_game_placement__lte=8),
                name="game_placement_range",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.game} place {self.in_game_placement}"


class TieResolution(models.Model):
    class Method(models.TextChoices):
        MANUAL = "MANUAL", "Organizer decision"
        EXTRA_MATCHES = "EXTRA_MATCHES", "Extra matches"

    class State(models.TextChoices):
        PENDING = "PENDING", "Pending extra matches"
        AWAITING_RESOLUTION = "AWAITING_RESOLUTION", "Awaiting another tie resolution"
        CONFIRMED = "CONFIRMED", "Confirmed"
        SUPERSEDED = "SUPERSEDED", "Superseded"

    draw = models.ForeignKey(
        StageDraw, on_delete=models.PROTECT, related_name="tie_resolutions"
    )
    group = models.ForeignKey(
        StageGroup,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="tie_resolutions",
    )
    parent = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="children"
    )
    method = models.CharField(max_length=16, choices=Method.choices)
    state = models.CharField(max_length=24, choices=State.choices)
    source_fingerprint = models.CharField(max_length=64)
    contenders = models.ManyToManyField(StageEntry, related_name="tie_resolutions")
    places = models.PositiveSmallIntegerField(validators=[MinValueValidator(1)])
    decision_order = models.JSONField(default=list)
    created_at = models.DateTimeField(auto_now_add=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("created_at", "pk")
        constraints = [
            models.CheckConstraint(
                condition=Q(places__gte=1), name="tie_positive_places"
            )
        ]


class Round(models.Model):
    class State(models.TextChoices):
        DRAFT = "DRAFT", "Draft"
        PUBLISHED = "PUBLISHED", "Published"
        SUPERSEDED = "SUPERSEDED", "Superseded"

    class Section(models.TextChoices):
        NORMAL = "NORMAL", "Normal"
        UPPER = "UPPER", "Upper"
        LOWER = "LOWER", "Lower"
        FINALS = "FINALS", "Finals"
        TIEBREAK = "TIEBREAK", "Tiebreak"

    draw = models.ForeignKey(StageDraw, on_delete=models.PROTECT, related_name="rounds")
    version = models.PositiveIntegerField(default=1, validators=[MinValueValidator(1)])
    state = models.CharField(max_length=16, choices=State.choices, default=State.DRAFT)
    published_at = models.DateTimeField(null=True, blank=True)
    source_fingerprint = models.CharField(max_length=64, blank=True, default="")
    rematches_authorized = models.BooleanField(default=False)
    availability_snapshot = models.JSONField(default=dict, editable=False)
    group = models.ForeignKey(
        StageGroup,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="rounds",
    )
    tie_resolution = models.ForeignKey(
        TieResolution,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="rounds",
    )
    series_mode_override = models.CharField(
        max_length=16, blank=True, default="", choices=Stage.SeriesMode.choices
    )
    number = models.PositiveSmallIntegerField(validators=[MinValueValidator(1)])
    section = models.CharField(
        max_length=16, choices=Section.choices, default=Section.NORMAL
    )
    series_length_override = models.PositiveSmallIntegerField(
        null=True, blank=True, validators=[MinValueValidator(1)]
    )

    class Meta:
        ordering = ("number", "pk")
        constraints = [
            models.UniqueConstraint(
                fields=("draw", "section", "number", "version"),
                condition=Q(group__isnull=True),
                name="unique_draw_round_version",
            ),
            models.UniqueConstraint(
                fields=("draw", "group", "section", "number", "version"),
                condition=Q(group__isnull=False),
                name="unique_group_round_version",
            ),
            models.UniqueConstraint(
                fields=("draw", "section", "number"),
                condition=Q(group__isnull=True) & ~Q(state="SUPERSEDED"),
                name="one_current_draw_round",
            ),
            models.UniqueConstraint(
                fields=("draw", "group", "section", "number"),
                condition=Q(group__isnull=False) & ~Q(state="SUPERSEDED"),
                name="one_current_group_round",
            ),
            models.CheckConstraint(
                condition=Q(version__gte=1), name="round_positive_version"
            ),
            models.CheckConstraint(
                condition=Q(state="SUPERSEDED")
                | Q(state="DRAFT", published_at__isnull=True)
                | Q(state="PUBLISHED", published_at__isnull=False),
                name="round_publication_state",
            ),
            models.CheckConstraint(
                condition=Q(series_mode_override="")
                | Q(section="TIEBREAK", series_mode_override="BEST_OF"),
                name="round_decisive_tiebreak_mode",
            ),
            models.CheckConstraint(
                condition=Q(series_length_override__isnull=True)
                | Q(series_length_override__gte=1),
                name="round_series_override_positive",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.draw} round {self.number}"


class Match(models.Model):
    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        CONDITIONAL = "CONDITIONAL", "Conditional"
        NOT_REQUIRED = "NOT_REQUIRED", "Not required"
        LIVE = "LIVE", "Live"
        FINAL = "FINAL", "Final"

    class Outcome(models.TextChoices):
        PLAYED = "PLAYED", "Played"
        FORFEIT = "FORFEIT", "Forfeit"
        DOUBLE_FORFEIT = "DOUBLE_FORFEIT", "Double forfeit"
        BYE = "BYE", "Bye"
        EMPTY = "EMPTY", "Empty"

    round = models.ForeignKey(Round, on_delete=models.PROTECT, related_name="matches")
    number = models.PositiveSmallIntegerField(validators=[MinValueValidator(1)])
    code = models.CharField(max_length=128)
    scheduled_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(
        max_length=16, choices=Status.choices, default=Status.PENDING
    )
    series_length_override = models.PositiveSmallIntegerField(
        null=True, blank=True, validators=[MinValueValidator(1)]
    )
    applied_series_length = models.PositiveSmallIntegerField(
        null=True, blank=True, validators=[MinValueValidator(1)]
    )
    applied_series_mode = models.CharField(
        max_length=16, blank=True, default="", choices=Stage.SeriesMode.choices
    )
    side_one_score = models.PositiveSmallIntegerField(null=True, blank=True)
    side_two_score = models.PositiveSmallIntegerField(null=True, blank=True)
    outcome = models.CharField(max_length=20, choices=Outcome.choices, blank=True)
    winner = models.ForeignKey(
        StageEntry,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="won_matches",
    )
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    removal_effect = models.JSONField(default=dict, editable=False)

    class Meta:
        ordering = ("round__number", "number", "pk")
        constraints = [
            models.UniqueConstraint(
                fields=("round", "number"), name="unique_round_match"
            ),
            models.CheckConstraint(
                condition=Q(series_length_override__isnull=True)
                | Q(series_length_override__gte=1),
                name="match_series_override_positive",
            ),
            models.CheckConstraint(
                condition=Q(applied_series_length__isnull=True)
                | Q(applied_series_length__gte=1),
                name="match_applied_series_positive",
            ),
        ]

    @property
    def effective_series_mode(self) -> str:
        return (
            self.applied_series_mode
            or self.round.series_mode_override
            or self.round.draw.stage.series_mode
        )

    @property
    def effective_series_length(self) -> int:
        return (
            self.applied_series_length
            or self.series_length_override
            or self.round.series_length_override
            or self.round.draw.stage.default_series_length
        )

    def __str__(self) -> str:
        return self.code


class MatchSlot(models.Model):
    class SourceOutcome(models.TextChoices):
        WINNER = "WINNER", "Winner"
        LOSER = "LOSER", "Loser"

    match = models.ForeignKey(Match, on_delete=models.PROTECT, related_name="slots")
    position = models.PositiveSmallIntegerField()
    entry = models.ForeignKey(
        StageEntry,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="direct_match_slots",
    )
    source_match = models.ForeignKey(
        Match,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="dependent_slots",
    )
    source_outcome = models.CharField(
        max_length=12, choices=SourceOutcome.choices, blank=True
    )
    is_empty = models.BooleanField(default=False)
    is_resolved = models.BooleanField(default=False)
    resolved_entry = models.ForeignKey(
        StageEntry,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="resolved_match_slots",
    )

    class Meta:
        ordering = ("position", "pk")
        constraints = [
            models.UniqueConstraint(
                fields=("match", "position"), name="unique_match_slot_position"
            ),
            models.CheckConstraint(
                condition=Q(position__in=(1, 2)), name="match_slot_position_one_or_two"
            ),
            models.CheckConstraint(
                condition=(
                    Q(entry__isnull=False, source_match__isnull=True, is_empty=False)
                    | Q(entry__isnull=True, source_match__isnull=False, is_empty=False)
                    | Q(entry__isnull=True, source_match__isnull=True, is_empty=True)
                ),
                name="match_slot_has_one_source",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        source_match__isnull=False,
                        source_outcome__in=("WINNER", "LOSER"),
                    )
                    | Q(source_match__isnull=True, source_outcome="")
                ),
                name="match_slot_outcome_matches_source",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.match} slot {self.position}"


class ChangeSet(models.Model):
    competition = models.ForeignKey(
        Competition, on_delete=models.PROTECT, related_name="changes"
    )
    revision = models.PositiveBigIntegerField()
    kind = models.CharField(max_length=40)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="competition_changes",
    )
    internal_reason = models.TextField(blank=True)
    private_data = models.JSONField(default=dict)
    public_data = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("revision", "pk")
        constraints = [
            models.UniqueConstraint(
                fields=("competition", "revision"),
                name="unique_competition_change_revision",
            )
        ]

    def __str__(self) -> str:
        return f"{self.competition} revision {self.revision}"
