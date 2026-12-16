import os
from fastapi import HTTPException
from sqlalchemy import text
from .discovery import discover


def capabilities():
    enabled = os.getenv("AGENT_SKILLS_ENABLED", "false").lower() == "true"
    return dict(
        enabled=enabled,
        **{
            key: enabled
            and os.getenv("SKILL_" + key.upper() + "_ENABLED", "false").lower()
            == "true"
            for key in ("composition", "plans", "creator")
        }
    )


def catalog(db=None, user=None, pins=None):
    entries = {}
    for key, item in discover().items():
        entries[key] = dict(
            **item.public(),
            tools=list(item.tools),
            children=["official/" + x for x in item.children],
            resources=list(item.resources),
            digest=item.digest,
            enabled=True,
            allow_auto=item.invocation == "both"
        )
    if db is not None:
        from .versions import private_entries

        entries.update(private_entries(db, user, pins or {}))
        for key, enabled, auto in db.execute(
            text(
                "SELECT skill_id,enabled,allow_auto FROM skill_preferences WHERE user_id=:u FOR SHARE"
            ),
            dict(u=user),
        ):
            if key in entries:
                item = entries[key]
                item.update(
                    enabled=enabled,
                    allow_auto=auto
                    and (item["origin"] == "user" or item["invocation"] == "both"),
                )
    return entries


def allowed(item):
    flags = capabilities()
    if item["origin"] == "user" and item.get("children") and not flags["composition"]:
        return False
    return item["enabled"] and (
        flags["creator"]
        or (item["origin"] == "official" and item["name"] != "skill-creator")
    )


def require_selection(entries, ids):
    if len(ids) > (3 if capabilities()["composition"] else 1):
        raise HTTPException(422, "本次选择超出数量限制")
    for key in ids:
        if key not in entries:
            raise HTTPException(404 if key.startswith("user/") else 422, "技能不存在")
        if not allowed(entries[key]):
            raise HTTPException(409, "所选技能已停用，请重新选择")


def tools_for(state, owner=None):
    return {
        tool
        for step in state.get("skill_plan", [])
        if not owner or step["skill_id"] == owner
        for tool in step["tools"]
    }


def authorized_tools(entries):
    return {
        tool
        for item in entries.values()
        if item["origin"] == "official" and allowed(item)
        for tool in item["tools"]
    }
