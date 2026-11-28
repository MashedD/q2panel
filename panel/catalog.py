"""Read-only knowledge from catalog/: components, cvar definitions, built-in templates."""
from __future__ import annotations

from functools import cache

import yaml

from .config import PROJECT_ROOT

CATALOG = PROJECT_ROOT / "catalog"


@cache
def mods() -> dict:
    return yaml.safe_load((CATALOG / "mods.yaml").read_text())


def components() -> dict[str, dict]:
    return mods()["components"]


def game_mods() -> dict[str, dict]:
    return {k: v for k, v in components().items() if v["kind"] == "mod"}


def secret_names() -> dict[str, dict]:
    return mods()["secrets"]


@cache
def cvars() -> dict[str, dict]:
    """name -> definition. A cvar defined by several components keeps all of them in `components`."""
    result: dict[str, dict] = {}
    for path in sorted((CATALOG / "cvars").glob("*.yaml")):
        data = yaml.safe_load(path.read_text())
        for item in data["cvars"]:
            item = {**item, "default": None if item.get("default") is None else str(item["default"])}
            if "options" in item:
                item["options"] = [str(o) for o in item["options"]]
            existing = result.get(item["name"])
            if existing:
                existing["components"].append(data["component"])
            else:
                result[item["name"]] = {**item, "components": [data["component"]]}
    return result


CATEGORY_ORDER = ["General", "Match", "Gameplay", "Item respawn", "Teams", "Votes", "Maps", "HUD", "Chat", "Demos",
                  "Downloads", "Network", "Security", "Anticheat", "Flood", "Stats", "Config downloads", "Logging", "System"]


def row_sort_key(row: dict) -> tuple:
    """Sort cvar rows by a sensible category order, unknown (custom) cvars last."""
    category = (row.get("def") or {}).get("category")
    rank = CATEGORY_ORDER.index(category) if category in CATEGORY_ORDER else len(CATEGORY_ORDER) + (category is None)
    return rank, row["name"]


def cvars_for(mod: str) -> list[dict]:
    """Engine cvars plus the mod's own."""
    return [c for c in cvars().values() if "q2pro" in c["components"] or mod in c["components"]]


@cache
def templates() -> list[dict]:
    return yaml.safe_load((CATALOG / "templates.yaml").read_text())["templates"]


def validate(name: str, value: str) -> str | None:
    """Error message if the value is invalid for a known cvar, else None."""
    if '"' in value or "\n" in value:
        return "value may not contain double quotes or newlines"
    definition = cvars().get(name)
    if not definition or "$" in value:
        return None
    kind = definition["type"]
    try:
        if kind == "bool" and value not in ("0", "1"):
            return "must be 0 or 1"
        if kind == "int":
            number = int(value)
        elif kind == "float":
            number = float(value)
        else:
            number = None
    except ValueError:
        return f"must be a {kind}"
    if number is not None:
        if "min" in definition and number < definition["min"]:
            return f"must be at least {definition['min']}"
        if "max" in definition and number > definition["max"]:
            return f"must be at most {definition['max']}"
    if kind == "enum" and value not in definition["options"]:
        return f"must be one of {', '.join(definition['options'])}"
    return None
