"""Personal workstation designs based on career milestones."""

# Leave one side available for the role's tools. History changes only at
# milestones, so a desk doesn't shuffle every time the roster refreshes.
ROLE_DESKS = {
    "dev": ("Graphite", "Mint", "mug"),
    "design": ("Maple", "Honey", "bloom"),
    "analyst": ("Walnut", "Lagoon", "books"),
    "manager": ("Walnut", "Lilac", "lamp"),
    "flex": ("Oak", "Mint", "plant"),
    "art": ("Rosewood", "Berry", "bloom"),
    "animation": ("Cloud", "Lilac", "cat"),
    "audio": ("Graphite", "Lilac", "tank"),
    "qa": ("Maple", "Mint", "lamp"),
    "ops": ("Graphite", "Lagoon", "mug"),
    "writer": ("Walnut", "Honey", "books"),
    "research": ("Oak", "Lagoon", "books"),
    "security": ("Graphite", "Berry", "lamp"),
    "game": ("Maple", "Berry", "castle"),
    "tools": ("Cloud", "Lagoon", "plant"),
}


def suggested_desk(person):
    finish, accent, item = ROLE_DESKS[person["role"]]
    jobs = person.get("jobs", 0)
    # Mentoring, long assignments and repeated sessions leave different
    # keepsakes. Vary them within a role without using private task titles.
    index = person["number"] - 1
    if person.get("interns", 0):
        item = ("cat", "bloom", "books")[index % 3]
    elif jobs >= 10:
        item = ("tank", "castle", "cat", "lamp")[index % 4]
    elif person.get("seconds", 0) >= 4 * 3600:
        item = ("plant", "mug", "lamp")[index % 3]
    elif jobs >= 3:
        item = ("books", "bloom", "plant")[index % 3]
    left = (person["number"] + min(jobs, 1)) % 2
    return dict(finish=finish, accent=accent,
                left=item if left else "auto", right="auto" if left else item)
