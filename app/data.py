import random

from app.models import Conflict, Guest, Table

FAMILY_SURNAMES = [
    "Sharma", "Verma", "Gupta", "Iyer", "Nair", "Kapoor", "Reddy", "Patel",
    "Singh", "Mehta", "Joshi", "Kulkarni", "Rao", "Desai", "Malhotra", "Khanna",
    "Bose", "Banerjee", "Chatterjee", "Mukherjee", "Menon", "Pillai", "Subramanian",
    "Krishnan", "Agarwal", "Bansal", "Mittal", "Goyal", "Arora", "Sethi",
    "Bhatia", "Chawla", "Chopra", "Bedi", "Gill", "Dhillon", "Sandhu", "Grewal",
    "Thakur", "Chauhan", "Rajput", "Mishra", "Pandey", "Tiwari", "Dubey", "Shukla",
    "Srivastava", "Tripathi", "Sinha", "Prasad", "Choudhary", "Yadav", "Kaur",
    "Shah", "Parikh", "Trivedi", "Bhatt", "Vyas", "Modi", "Panchal", "Jain",
    "Kothari", "Sanghvi", "Doshi", "Kamat", "Shenoy", "Pai", "Hegde", "Shetty",
    "Karanth", "Murthy", "Sastry", "Venkatesh", "Natarajan", "Ranganathan",
    "Sundaram", "Balasubramanian", "Chandran", "Warrier", "Nambiar", "Kurup",
    "Varma", "Ahuja", "Tandon", "Suri",
]

MALE_FIRST_NAMES = [
    "Aarav", "Vivaan", "Aditya", "Vihaan", "Arjun", "Rohan", "Vikram", "Rajesh",
    "Suresh", "Ramesh", "Mahesh", "Anil", "Sunil", "Sanjay", "Deepak", "Nikhil",
    "Karan", "Siddharth", "Pranav", "Karthik", "Harsh", "Manish", "Gaurav",
    "Ashish", "Amit", "Varun", "Tushar", "Akash", "Rahul", "Dev", "Kabir",
    "Rishi", "Dhruv", "Ishaan", "Kunal", "Tarun", "Naveen", "Prakash", "Mohan",
    "Govind",
]

FEMALE_FIRST_NAMES = [
    "Ananya", "Diya", "Kavya", "Isha", "Priya", "Neha", "Pooja", "Sneha",
    "Ritu", "Meera", "Sunita", "Anita", "Kavita", "Rekha", "Geeta", "Sita",
    "Lakshmi", "Radha", "Asha", "Usha", "Shreya", "Aditi", "Tanvi", "Riya",
    "Nisha", "Divya", "Swati", "Shweta", "Anjali", "Kirti", "Bhavna", "Maya",
    "Nandini", "Pallavi", "Vidya", "Shobha", "Sarita", "Kiran", "Aarti", "Rani",
]

SENIOR_MALE_NAMES = [
    "Brijmohan", "Harish", "Kailash", "Jagdish", "Ramchandra", "Vishwanath",
    "Omprakash", "Satish", "Shyam", "Narayan", "Dinesh", "Balkrishna",
]

SENIOR_FEMALE_NAMES = [
    "Kamla", "Savitri", "Shakuntala", "Pushpa", "Sushila", "Indira",
    "Padma", "Sudha", "Nirmala", "Kanta", "Vimala", "Saraswati",
]

WARM_TABLE_LABELS = [
    "Heater Hearth", "Fireside Royal", "Shawl Sanctuary", "Pashmina Corner",
    "Saffron Lounge", "Marigold Warmth", "Ghee Diya Alcove", "Angithi Suite",
]

MODERATE_TABLE_LABELS = [
    "Courtyard Central", "Mandap View", "Jasmine Terrace", "Lotus Pavilion",
    "Chandelier Hall", "Silk Canopy", "Sitar Stage", "Rosewater Deck",
]

CHILLY_TABLE_LABELS = [
    "Main Gate Breeze", "Lawn Veranda", "Fountain Edge", "Baraat Entry",
    "Garden Archway", "North Doorway", "Outdoor Canopy", "Starlight Steps",
]


def generate_wedding_data(
    seed: int = 42,
) -> tuple[list[Table], list[Guest], list[Conflict]]:
    """Deterministically generate 52 tables, 400 guests (~85 families), and 8 conflicts."""
    rng = random.Random(seed)

    # 52 tables (capacity 8 each = 416 seats):
    # - 18 warm_indoor (8 wheelchair accessible)
    # - 20 moderate (6 wheelchair accessible)
    # - 14 chilly_door (4 wheelchair accessible)
    # Total wheelchair accessible = 18 (>= 15)
    tables: list[Table] = []
    zone_plan = [
        ("warm_indoor", 18, 8, WARM_TABLE_LABELS),
        ("moderate", 20, 6, MODERATE_TABLE_LABELS),
        ("chilly_door", 14, 4, CHILLY_TABLE_LABELS),
    ]
    t_idx = 1
    for zone, count, accessible_count, labels in zone_plan:
        for i in range(count):
            label = labels[i % len(labels)]
            suffix = f" {i // len(labels) + 1}" if i >= len(labels) else ""
            tables.append(
                Table(
                    id=f"T{t_idx:02d}",
                    name=f"{label}{suffix}",
                    capacity=8,
                    zone=zone,
                    wheelchair_accessible=i < accessible_count,
                )
            )
            t_idx += 1

    # Generate 85 families totaling exactly 400 guests.
    # Start with 85 families of size 3..6 adjusted so sum == 400.
    num_families = 85
    family_sizes = [rng.randint(3, 6) for _ in range(num_families)]
    while sum(family_sizes) < 400:
        idx = rng.randrange(num_families)
        if family_sizes[idx] < 7:
            family_sizes[idx] += 1
    while sum(family_sizes) > 400:
        idx = rng.randrange(num_families)
        if family_sizes[idx] > 2:
            family_sizes[idx] -= 1

    # Build exact demographic targets: 60 seniors, 40 children, 300 adults.
    target_seniors = 60
    target_children = 40
    guest_roles: list[str] = (
        ["senior"] * target_seniors
        + ["child"] * target_children
        + ["adult"] * (400 - target_seniors - target_children)
    )
    rng.shuffle(guest_roles)

    # Mark 12 wheelchair users (8 among seniors, 4 among adults).
    senior_indices = [i for i, r in enumerate(guest_roles) if r == "senior"]
    adult_indices = [i for i, r in enumerate(guest_roles) if r == "adult"]
    wheelchair_indices = set(rng.sample(senior_indices, 8) + rng.sample(adult_indices, 4))

    # Mark ~25 VIPs (head of first few families and selected elders).
    vip_indices = set(rng.sample(senior_indices, 10) + rng.sample(adult_indices, 15))

    guests: list[Guest] = []
    g_idx = 0
    for f_idx, size in enumerate(family_sizes):
        surname = FAMILY_SURNAMES[f_idx % len(FAMILY_SURNAMES)]
        family_id = f"F{f_idx + 1:02d}"
        for member_idx in range(size):
            role = guest_roles[g_idx]
            is_female = rng.random() < 0.5
            if role == "senior":
                first_name = (
                    rng.choice(SENIOR_FEMALE_NAMES)
                    if is_female
                    else rng.choice(SENIOR_MALE_NAMES)
                )
            else:
                first_name = (
                    rng.choice(FEMALE_FIRST_NAMES)
                    if is_female
                    else rng.choice(MALE_FIRST_NAMES)
                )

            # Give iconic names to first couple families for realistic conflicts
            full_name = f"{first_name} {surname}"
            needs_wheelchair = g_idx in wheelchair_indices
            needs_warmth = (role == "senior") or needs_wheelchair and rng.random() < 0.5

            guests.append(
                Guest(
                    id=f"G{g_idx + 1:03d}",
                    name=full_name,
                    family_id=family_id,
                    age_group=role,
                    needs_wheelchair=needs_wheelchair,
                    needs_warmth=needs_warmth,
                    vip=g_idx in vip_indices,
                )
            )
            g_idx += 1

    # Ensure 8 distinct realistic conflict pairs from distinct families.
    family_map: dict[str, list[Guest]] = {}
    for g in guests:
        family_map.setdefault(g.family_id, []).append(g)

    def pick_from_family(family_id: str, prefer_age: str | None = None) -> Guest:
        members = family_map[family_id]
        if prefer_age:
            for m in members:
                if m.age_group == prefer_age:
                    return m
        return members[0]

    def find_family_by_surname(surname: str, fallback_idx: int) -> str:
        for f_idx in range(num_families):
            if FAMILY_SURNAMES[f_idx % len(FAMILY_SURNAMES)] == surname:
                return f"F{f_idx + 1:02d}"
        return f"F{fallback_idx + 1:02d}"

    conflict_specs = [
        ("Sharma", "Verma", "senior", "Sharma Uncle vs Verma Uncle - 2019 property dispute"),
        ("Kapoor", "Malhotra", "adult", "Rohan vs Ex-colleague - unresolved office rivalry"),
        ("Gupta", "Bansal", "adult", "Business contract disagreement from 2022"),
        ("Iyer", "Nair", "senior", "Long-standing cricket commentary feud"),
        ("Patel", "Shah", "adult", "Family land boundary dispute in Surat"),
        ("Singh", "Gill", "adult", "Heated wedding sangeet song selection argument"),
        ("Reddy", "Rao", "adult", "College alumni committee fallout"),
        ("Joshi", "Mehta", "adult", "Parking space feud at the engagement party"),
    ]

    conflicts: list[Conflict] = []
    seen_pairs: set[tuple[str, str]] = set()
    for idx, (sur_a, sur_b, age_pref, reason) in enumerate(conflict_specs):
        f_a = find_family_by_surname(sur_a, idx * 2)
        f_b = find_family_by_surname(sur_b, idx * 2 + 1)
        ga = pick_from_family(f_a, age_pref)
        gb = pick_from_family(f_b, age_pref)
        if ga.id == gb.id:
            continue
        pair = (min(ga.id, gb.id), max(ga.id, gb.id))
        if pair in seen_pairs:
            continue
        seen_pairs.add(pair)
        conflicts.append(Conflict(guest_a_id=ga.id, guest_b_id=gb.id, reason=reason))

    return tables, guests, conflicts
