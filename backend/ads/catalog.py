"""The ad catalog: 8 arms with 5 creatives each, loaded from ads/catalog.json into Postgres."""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache

from django.conf import settings
from django.db import transaction

from ads.models import Arm, Creative


@dataclass(frozen=True)
class CatalogArm:
    id: int
    label: str
    short_label: str  # e.g. "Worn · classic fade", for tight spaces
    photo_type: str
    style: str
    creatives: tuple[tuple[int, str, str], ...]  # (creative id, path, photo file)


def load_catalog(path=None) -> int:
    """Insert or update arms and creatives from the JSON catalog. Returns the number of arms."""
    data = json.loads((path or settings.CATALOG_PATH).read_text(encoding="utf-8"))
    with transaction.atomic():
        for a in data["arms"]:
            arm, _ = Arm.objects.update_or_create(
                id=a["id"],
                defaults={
                    "slug": a["slug"],
                    "photo_type": a["photo_type"],
                    "style": a["style"],
                    "label": a["label"],
                },
            )
            for c in a["creatives"]:
                Creative.objects.update_or_create(
                    path=c["path"],
                    defaults={"arm": arm, "photo": c["photo"], "width": c["width"], "height": c["height"]},
                )
    catalog.cache_clear()
    return len(data["arms"])


@lru_cache(maxsize=1)
def catalog() -> tuple[CatalogArm, ...]:
    """Arms in id order, cached for the life of the process (the catalog never changes at runtime)."""
    arms = []
    for arm in Arm.objects.prefetch_related("creatives").order_by("id"):
        creatives = tuple((c.id, c.path, c.photo) for c in sorted(arm.creatives.all(), key=lambda c: c.path))
        photo = "Worn" if arm.photo_type == "wearing" else "Shoe only"
        short = f"{photo} · {arm.style.replace('_', ' ')}"
        arms.append(CatalogArm(arm.id, arm.label, short, arm.photo_type, arm.style, creatives))
    if [a.id for a in arms] != list(range(len(arms))):
        raise RuntimeError("arm ids must be 0..n-1; run `manage.py load_catalog`")
    return tuple(arms)
