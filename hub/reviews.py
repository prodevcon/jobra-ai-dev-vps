"""Resolve explicit review assignments against the current T3 catalog."""
import os
from pathlib import Path
import tomllib


def read_rules():
    """Parse the configured TOML file or inline rules and reject malformed targets."""
    path = os.getenv("HUB_REVIEW_FILE")
    text = Path(path).read_text(encoding="utf-8") if path else os.getenv("HUB_REVIEW_RULES", "")
    rules = tomllib.loads(text)
    for source, target in rules.items():
        if (not isinstance(target, str) or "/" not in target
                or any(not part.strip() for key in (source, target) for part in key.split("/", 1))):
            raise ValueError("invalid review rule")
    return rules


def apply_rules(catalog):
    """Prefer model rules over provider defaults when assigning reviewers.

    An invalid policy disables automatic assignment. An ambiguous, hidden or
    self-referencing target leaves the affected model without an automatic reviewer.
    """
    try:
        rules = read_rules()
    except (OSError, ValueError):
        # Keep manual selection available, but never silently bypass a broken policy.
        return {**catalog, "models": [dict(m, autoReviewer=None, autoReviewError="Review-Konfiguration ungültig")
                                      for m in catalog["models"]]}
    if not rules:
        return catalog

    def key(model):
        return model["provider"] + "/" + model["label"]

    targets = {}
    for model in catalog["models"]:
        if not model.get("isHidden"):
            targets.setdefault(key(model), []).append(model["id"])

    def assign(model):
        target = rules.get(key(model), rules.get(model["provider"]))
        if target is None:
            return model
        matches = targets.get(target, [])
        if len(matches) != 1 or matches[0] == model["id"]:
            return dict(model, autoReviewer=None, autoReviewError="Reviewer nicht verfügbar: " + target)
        return dict(model, autoReviewer=matches[0])

    return {**catalog, "models": [assign(m) for m in catalog["models"]]}
