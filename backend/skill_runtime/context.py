from .discovery import discover
from .loader import load
from .templates import TEMPLATES


def instructions(item, count):
    if item["origin"] == "user":
        definition = item["definition"]
        return {
            "template": TEMPLATES.get(definition.get("template")),
            "task_description": definition["description"],
            "input": definition["input"],
            "actions": definition["actions"],
            "output": definition["output"],
            "stop": definition["stop"],
        }
    entry = discover()[item["skill_id"]]
    if entry.digest != item["digest"]:
        raise ValueError("version mismatch")
    return load(entry, count)
