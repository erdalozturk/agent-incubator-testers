"""Department themes for the permanent studios and individual flex teams."""

from backend.platform.facts import load

ROLES = [row[0] for row in load("roles")["teams"]]
# Seat maps can repeat a role or contain vacant seats. Count each employee once.
ROOM_ROLES = {role: {role} for role in ROLES}
for studio in load("studios"):
    ROOM_ROLES[studio["id"]] = set(studio["roles"]) - {None}

# Each column is a career milestone. The signature display stays in place.
#                    Carpet      Pattern         Signature    First job    4 hours    10 jobs     Mentoring
THEMES = {
    "engineering": ("Midnight", "Cross stitch", "Aquarium", "Arcade", "Bonsai", "Trophy", "Library"),
    "creative": ("Berry", "Daisies", "Orchids", "Lanterns", "Palm", "Arcade", "Bunting"),
    "sound": ("Amber", "Waves", "Stereo", "Arcade", "Ivy", "Trophy", "Lanterns"),
    "production": ("Orchid", "Plaid", "Globe", "Library", "Bonsai", "Bunting", "Trophy"),
    "dev": ("Lagoon", "Cross stitch", "Arcade", "Aquarium", "Bonsai", "Trophy", "Library"),
    "design": ("Amber", "Terrazzo", "Lanterns", "Orchids", "Ivy", "Arcade", "Bunting"),
    "analyst": ("Forest", "Diamonds", "Globe", "Bonsai", "Palm", "Trophy", "Library"),
    "manager": ("Orchid", "Plaid", "Palm", "Globe", "Library", "Bunting", "Trophy"),
    "flex": ("Midnight", "Stars", "Ivy", "Lanterns", "Bonsai", "Trophy", "Bunting"),
    "art": ("Berry", "Daisies", "Orchids", "Palm", "Aquarium", "Lanterns", "Bunting"),
    "animation": ("Orchid", "Stars", "Arcade", "Bunting", "Stereo", "Trophy", "Lanterns"),
    "audio": ("Amber", "Waves", "Stereo", "Lanterns", "Ivy", "Trophy", "Arcade"),
    "qa": ("Forest", "Plaid", "Bonsai", "Lanterns", "Globe", "Trophy", "Library"),
    "ops": ("Lagoon", "Herringbone", "Globe", "Aquarium", "Palm", "Trophy", "Bonsai"),
    "writer": ("Amber", "Herringbone", "Library", "Ivy", "Lanterns", "Globe", "Bunting"),
    "research": ("Lagoon", "Waves", "Aquarium", "Library", "Bonsai", "Trophy", "Globe"),
    "security": ("Midnight", "Diamonds", "Bonsai", "Globe", "Ivy", "Trophy", "Library"),
    "game": ("Berry", "Stars", "Arcade", "Stereo", "Aquarium", "Trophy", "Bunting"),
    "tools": ("Midnight", "Terrazzo", "Lanterns", "Arcade", "Bonsai", "Trophy", "Library"),
}


def keepsake(members, first, long_work, experienced, mentor):
    def total(field):
        return sum(p.get(field) or 0 for p in members)

    if total("interns"):
        return mentor, "Mentored interns"
    if total("jobs") >= 10:
        return experienced, "10+ assignments"
    if total("seconds") >= 4 * 3600:
        return long_work, "4+ hours of work"
    if total("jobs"):
        return first, "First assignment"
    return "None", "Role theme"


def suggested_rooms(employees):
    styles, reasons = {}, {}
    for room, roles in ROOM_ROLES.items():
        members = [p for p in employees if p["role"] in roles]
        carpet, pattern, left, *rewards = THEMES[room]
        right, reasons[room] = keepsake(members, *rewards)
        styles[room] = dict(carpet=carpet, pattern=pattern, left=left, right=right)
    return styles, reasons
