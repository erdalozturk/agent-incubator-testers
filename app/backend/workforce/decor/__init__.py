"""Persist explicit choices only. Compose automatic designs when reading the roster."""

import json

from backend.workforce.decor.desks import suggested_desk
from backend.workforce.decor.rooms import ROOM_ROLES, suggested_rooms
from backend.platform.facts import load

OPTIONS = load("decorations")


def validate(style, fields):
    if (not isinstance(style, dict) or style.keys() != fields.keys()
        or any(not isinstance(style[k], str) or style[k] not in OPTIONS[group]
               for k, group in fields.items())):
        raise ValueError()


def save_department(c, key, style):
    fields = {"carpet": "carpets", "pattern": "patterns"}
    if isinstance(style, dict) and "garland" in style:
        fields["garland"] = "garlands"  # Support existing 0.4 clients.
    else:
        fields.update(left="decorations", right="decorations")
    if not isinstance(key, str) or key not in ROOM_ROLES:
        raise ValueError()
    if style is None:
        c.execute("delete from metadata where key=?", ("dept:" + key,))
        return
    validate(style, fields)
    c.execute("insert or replace into metadata values(?,?)",
              ("dept:" + key, json.dumps(style, sort_keys=True)))


def save_desk(c, key, style):
    if (
        not isinstance(key, str)
        or not c.execute(
            "select 1 from employees where key=?", (key,)
        ).fetchone()
    ):
        raise ValueError()
    if style is None:
        c.execute("delete from desk_styles where employee=?", (key,))
        return
    fields = {
        "finish": "finish",
        "accent": "accent",
        "left": "items",
        "right": "items",
    }
    validate(style, fields)
    c.execute(
        "insert into desk_styles values(?,?) on conflict(employee) do update set style=excluded.style",
        (key, json.dumps(style, sort_keys=True)),
    )


def edit(c, request):
    if set(request) in ({"autoDesks"}, {"autoRooms"}):
        key, enabled = next(iter(request.items()))
        if not isinstance(enabled, bool):
            raise ValueError()
        c.execute("insert or replace into metadata values(?,?)",
                  (key, "on" if enabled else "off"))
    elif set(request) == {"department", "style"}:
        save_department(c, request["department"], request["style"])
    elif set(request) == {"key", "deskStyle"}:
        save_desk(c, request["key"], request["deskStyle"])
    else:
        return False
    return True


def decorate(c, team):
    for key, style in c.execute("select employee, style from desk_styles"):
        team[key]["deskStyle"] = json.loads(style)
        team[key]["manualDesk"] = True
    settings = dict(c.execute(
        "select key,value from metadata where key in ('autoDesks','autoRooms') or key like 'dept:%'"
    ))
    desks = settings.get("autoDesks") == "on"
    rooms = settings.get("autoRooms") == "on"
    if desks:
        for person in team.values():
            suggestion = suggested_desk(person)
            person["autoDeskStyle"] = suggestion
            person.setdefault("deskStyle", suggestion)
    manual = {k[5:]: json.loads(v) for k, v in settings.items() if k.startswith("dept:")}
    styles, reasons = suggested_rooms(team.values()) if rooms else ({}, {})
    return {
        "autoDesks": desks,
        "autoRooms": rooms,
        "autoRoomStyles": styles,
        "roomReasons": reasons,
        "manualRooms": list(manual),
        "departments": {**styles, **manual},
    }
