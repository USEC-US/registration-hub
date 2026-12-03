from .models import Competition, Stage


def bracket_state(competition: Competition | None) -> str:
    """One label for where a division's bracket stands, shared by admin pages."""
    if competition is None:
        return "No bracket"
    if competition.ended_at:
        return "Ended"
    # .all() so a prefetch_related("stages") caller pays no query here.
    stages = sorted(competition.stages.all(), key=lambda stage: stage.sequence)
    if not stages:
        return "Not set up"
    current = next(
        (stage for stage in stages if stage.status != Stage.Status.COMPLETE), None
    )
    if current is None:
        return "Complete"
    label = current.get_status_display()
    return f"{current.name} · {label}" if len(stages) > 1 else label
