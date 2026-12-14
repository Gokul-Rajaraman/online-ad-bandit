"""Postgres tables: the permanent record.

Redis holds the live posteriors; these tables hold every event, so the posteriors can always be rebuilt.
The worker writes events here; the API only touches the experiment tables.
"""

import uuid

from django.db import models


class Experiment(models.Model):
    class Kind(models.TextChoices):
        LIVE = "live", "Live (visitors only)"
        BOTS = "bots", "Bots"

    class Status(models.TextChoices):
        ACTIVE = "active", "Active"
        ARCHIVED = "archived", "Archived"

    name = models.CharField(max_length=100)
    kind = models.CharField(max_length=10, choices=Kind.choices, default=Kind.BOTS)
    scenario = models.CharField(max_length=50, default="default")
    policy = models.CharField(max_length=30, default="thompson")
    bot_rate = models.CharField(max_length=10, default="off")
    config = models.JSONField(default=dict, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.ARCHIVED)
    created_at = models.DateTimeField(auto_now_add=True)
    activated_at = models.DateTimeField(null=True, blank=True)
    archived_at = models.DateTimeField(null=True, blank=True)
    concluded_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["status"], condition=models.Q(status="active"), name="one_active_experiment"
            )
        ]

    def __str__(self):
        return f"#{self.pk} {self.name} ({self.kind}, {self.status})"


class Arm(models.Model):
    id = models.PositiveSmallIntegerField(primary_key=True)  # same index as in adbandit
    slug = models.CharField(max_length=60, unique=True)
    photo_type = models.CharField(max_length=20)
    style = models.CharField(max_length=30)
    label = models.CharField(max_length=120)

    class Meta:
        ordering = ["id"]

    def __str__(self):
        return f"{self.id}: {self.label}"


class Creative(models.Model):
    arm = models.ForeignKey(Arm, on_delete=models.CASCADE, related_name="creatives")
    path = models.CharField(max_length=200, unique=True)
    photo = models.CharField(max_length=100)
    width = models.PositiveIntegerField()
    height = models.PositiveIntegerField()

    def __str__(self):
        return self.path


class Visitor(models.Model):
    id = models.UUIDField(primary_key=True)
    is_bot = models.BooleanField(default=False)
    first_seen = models.DateTimeField(auto_now_add=True)


class Impression(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4)
    experiment = models.ForeignKey(Experiment, on_delete=models.CASCADE, related_name="impressions")
    policy = models.CharField(max_length=30)
    visitor = models.ForeignKey(Visitor, on_delete=models.CASCADE)
    session = models.UUIDField(null=True, blank=True)
    arm = models.ForeignKey(Arm, on_delete=models.PROTECT)
    creative = models.ForeignKey(Creative, on_delete=models.PROTECT)
    position = models.CharField(max_length=5)
    sampled_theta = models.FloatField()
    served_at = models.DateTimeField()
    deadline_at = models.DateTimeField()
    reward = models.SmallIntegerField(null=True, blank=True)  # null until the window closes
    dismissed = models.BooleanField(default=False)
    attributed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [models.Index(fields=["experiment", "served_at"])]


class Click(models.Model):
    impression = models.OneToOneField(Impression, on_delete=models.CASCADE, primary_key=True)
    clicked_at = models.DateTimeField()
    delay_ms = models.PositiveIntegerField()
    late = models.BooleanField(default=False)


class Dismissal(models.Model):
    impression = models.OneToOneField(Impression, on_delete=models.CASCADE, primary_key=True)
    dismissed_at = models.DateTimeField()


class Snapshot(models.Model):
    """The state of one experiment every 10 s while it gets traffic, for the history charts.

    Per-arm lists are indexed by arm id. Counts are cumulative since the experiment started.
    """

    experiment = models.ForeignKey(Experiment, on_delete=models.CASCADE, related_name="snapshots")
    at = models.DateTimeField()
    served = models.JSONField()  # impressions served, all visitors
    served_bot = models.JSONField()  # impressions served to bots
    successes = models.JSONField()
    failures = models.JSONField()
    dismissals = models.JSONField()
    p_best = models.JSONField()
    value_remaining = models.FloatField()
    regret = models.FloatField(default=0.0)  # bot traffic only, scored with the scenario's truth
    uniform_regret = models.FloatField(default=0.0)  # what a uniform split would have lost

    class Meta:
        ordering = ["at"]
        indexes = [models.Index(fields=["experiment", "at"])]


class ArmPause(models.Model):
    """An arm the dismiss-rate guardrail paused within one experiment."""

    experiment = models.ForeignKey(Experiment, on_delete=models.CASCADE, related_name="pauses")
    arm = models.ForeignKey(Arm, on_delete=models.PROTECT)
    paused_at = models.DateTimeField()
    impressions = models.PositiveIntegerField()
    dismissals = models.PositiveIntegerField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["experiment", "arm"], name="one_pause_per_arm")]
