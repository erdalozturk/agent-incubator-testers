"""Versioned wire messages. Only drawing inputs reach the rolling motion store."""
import json
import zlib
from typing import TypedDict


class MotionFrame(TypedDict):
    at: float
    clock: float
    poses: list
    kitten: dict | None


EVENTS = frozenset(("interaction", "dogInteraction", "petVisit", "gathering"))


def unpack(raw: bytes) -> tuple[list[MotionFrame], dict[int, dict]]:
    packet = json.loads(raw)
    legacy = isinstance(packet, list)
    if not legacy and (not isinstance(packet, dict) or packet.get("version") != 2):
        raise ValueError()
    frames = packet if legacy else packet["frames"]
    if not isinstance(frames, list) or not 1 <= len(frames) <= 40:
        raise ValueError()
    messages = {}
    for index, row in enumerate(frames):
        if not isinstance(row, dict):
            raise ValueError()
        if EVENTS.intersection(row):
            if not legacy:
                raise ValueError()
            messages[index] = {k: row.pop(k) for k in EVENTS if k in row}
    if not legacy:
        if not isinstance(packet["events"], list):
            raise ValueError()
        for message in packet["events"]:
            if not isinstance(message, dict):
                raise ValueError()
            i = message.pop("index", None)
            if (type(i) is not int or not 0 <= i < len(frames) or i in messages
                    or not message or not EVENTS.issuperset(message)):
                raise ValueError()
            messages[i] = message
        frames[0]["version"] = 2
    return frames, messages


def fields(row, names, **nested):
    if row is None:
        return None
    if not isinstance(row, dict):
        raise ValueError()
    result = {k: row[k] for k in names.split() if k in row and
              not isinstance(row[k], (list, dict))}
    for k, convert in nested.items():
        if k in row:
            result[k] = convert(row[k]) if row[k] is not None else None
    return result


def member(a):
    return fields(a, "id developer employee scheduled intern mentorId handoff look role state provider project",
                  deskStyle=lambda d: fields(d, "finish accent left right"),
                  event=lambda e: fields(e, "kind phase at"),
                  health=lambda h: fields(h, "signal compactions index_available index_complete refresh_suggested"))


def point(p):
    return fields(p, "x y jump")


def action(value):
    result = fields(value, "kind to spot seat host name assignment delegate replay pet group title")
    if result.get("kind") == "care" and value.get("task") in ("pet", "attention", "lap", "fetch", "pour"):
        result["task"] = value["task"]
    return result


def pose(p):
    return fields(p, "x y direction distance spot atDesk activity holding chatSide ownerWait meetingStanding seatedAt door care look",
                  action=action,
                  path=lambda steps: [1] if steps else [],
                  leaving=lambda l: fields(l, "pose at", edge=point),
                  visit=lambda v: fields(v, "host delegate assignment arrived"),
                  social=lambda s: fields(s, "kind index size since",
                      moments=lambda ms: [fields(m, "id at side gap") for m in ms]))


def seating(slots):
    if not isinstance(slots, dict) or not all(type(v) is int for v in slots.values()):
        raise ValueError()
    return slots


def drawing(row):
    return fields(row, "version at clock visitor staff",
        signature=lambda s: json.dumps(seating(json.loads(s)), separators=(",", ":")),
        zones=lambda zs: [fields(z, "id label name color rug k cap x width y height side rows", shared=seating) for z in zs],
        cast=lambda people: [member(p) for p in people],
        poses=lambda poses: [[key, pose(p)] for key, p in poses if isinstance(key, str)],
        kitten=lambda c: fields(c, "x y distance direction mode activity desk",
                                care=lambda v: fields(v, "kind who at"),
                                path=lambda path: [point(p) for p in path[:1]]),
        dog=lambda d: fields(d, "x y direction moving distance happyUntil action since friend paw",
                             ball=lambda b: fields(b, "from to y")),
        janitor=lambda j: fields(j, "x y direction distance walking phase errand elapsed job jobTime progress verified skipped done atHome look breakSpot"))


def encode(frames: list[MotionFrame]) -> bytes:
    # Independent batches remain seekable. Omit unchanged helper and pet poses
    # from disk, restoring them before serving either generation of client.
    saved = []
    previous = {}
    for frame in frames:
        row = drawing(frame)
        for key in ("kitten", "dog", "janitor", "visitor"):
            if key in previous and key in row and row[key] == previous[key]:
                del row[key]
            elif key in row:
                previous[key] = row[key]
        saved.append(row)
    return b"v2" + zlib.compress(json.dumps(saved, ensure_ascii=False,
        allow_nan=False, separators=(",", ":")).encode(), 6)


def decode(body: bytes) -> list[MotionFrame]:
    if not body.startswith(b"v2"):
        return json.loads(zlib.decompress(body))
    frames = json.loads(zlib.decompress(body[2:]))
    previous = {}
    for frame in frames:
        for key in ("kitten", "dog", "janitor", "visitor"):
            if key in frame:
                previous[key] = frame[key]
            elif key in previous:
                frame[key] = previous[key]
    return frames
