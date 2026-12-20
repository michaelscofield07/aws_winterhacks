import time
from collections import defaultdict

from ortools.sat.python import cp_model

from app.models import Conflict, Guest, MoveRecord, SeatingResult, Table

WARMTH_REWARDS = {
    "warm_indoor": 50,
    "moderate": 15,
    "chilly_door": -40,
}

STABILITY_REWARD = 120
FAMILY_TOGETHER_NEW_PENALTY = 25


def _count_hard_violations(
    assignments: dict[str, str],
    tables: list[Table],
    guests: list[Guest],
    conflicts: list[Conflict],
    wheelchair_weight: int,
) -> int:
    table_map = {t.id: t for t in tables}
    seat_usage: dict[str, int] = defaultdict(int)
    violations = 0

    for g in guests:
        t_id = assignments.get(g.id)
        if t_id is None or t_id not in table_map:
            violations += 1
            continue
        table = table_map[t_id]
        seat_usage[t_id] += wheelchair_weight if g.needs_wheelchair else 1
        if g.needs_wheelchair and not table.wheelchair_accessible:
            violations += 1

    for t in tables:
        if seat_usage[t.id] > t.capacity:
            violations += 1

    for c in conflicts:
        ta = assignments.get(c.guest_a_id)
        tb = assignments.get(c.guest_b_id)
        if ta is not None and tb is not None and ta == tb:
            violations += 1

    return violations


def _compute_warmth_score(
    assignments: dict[str, str],
    tables: list[Table],
    guests: list[Guest],
) -> int:
    table_map = {t.id: t for t in tables}
    score = 0
    for g in guests:
        if g.age_group == "senior" or g.needs_warmth:
            t_id = assignments.get(g.id)
            if t_id and t_id in table_map:
                score += WARMTH_REWARDS[table_map[t_id].zone]
    return score


def _solve_by_families(
    tables: list[Table],
    guests: list[Guest],
    conflicts: list[Conflict],
    time_limit_sec: float,
    wheelchair_weight: int,
) -> tuple[str, dict[str, str], float]:
    """Fast CP-SAT model that seats each family together as a unit (~85 x 52 vars)."""
    model = cp_model.CpModel()

    families: dict[str, list[Guest]] = defaultdict(list)
    for g in guests:
        families[g.family_id].append(g)

    guest_to_fam = {g.id: g.family_id for g in guests}
    # If any conflict is strictly inside a single family, atomic mode cannot satisfy it.
    fam_conflicts: set[tuple[str, str]] = set()
    for c in conflicts:
        fa = guest_to_fam.get(c.guest_a_id)
        fb = guest_to_fam.get(c.guest_b_id)
        if fa is None or fb is None:
            continue
        if fa == fb:
            return "INFEASIBLE", {}, 0.0
        fam_conflicts.add((min(fa, fb), max(fa, fb)))

    fam_ids = list(families.keys())
    fam_idx = {fid: i for i, fid in enumerate(fam_ids)}
    num_tables = len(tables)

    fam_seats = []
    fam_needs_wc = []
    fam_warmth_count = []
    for fid in fam_ids:
        members = families[fid]
        seats = sum(wheelchair_weight if g.needs_wheelchair else 1 for g in members)
        needs_wc = any(g.needs_wheelchair for g in members)
        warmth_cnt = sum(1 for g in members if g.age_group == "senior" or g.needs_warmth)
        fam_seats.append(seats)
        fam_needs_wc.append(needs_wc)
        fam_warmth_count.append(warmth_cnt)

    # Check if any single family exceeds max table capacity
    max_cap = max(t.capacity for t in tables)
    if any(s > max_cap for s in fam_seats):
        return "INFEASIBLE", {}, 0.0

    y: dict[tuple[int, int], cp_model.IntVar] = {}
    for i in range(len(fam_ids)):
        for j, t in enumerate(tables):
            if fam_needs_wc[i] and not t.wheelchair_accessible:
                continue
            if fam_seats[i] > t.capacity:
                continue
            y[i, j] = model.NewBoolVar(f"y_{i}_{j}")

    # Every family assigned to exactly 1 table
    for i in range(len(fam_ids)):
        allowed = [y[i, j] for j in range(num_tables) if (i, j) in y]
        if not allowed:
            return "INFEASIBLE", {}, 0.0
        model.AddExactlyOne(allowed)

    # Table capacities
    for j, t in enumerate(tables):
        terms = [fam_seats[i] * y[i, j] for i in range(len(fam_ids)) if (i, j) in y]
        model.Add(sum(terms) <= t.capacity)

    # Conflicts between families
    for fa, fb in fam_conflicts:
        ia, ib = fam_idx[fa], fam_idx[fb]
        for j in range(num_tables):
            if (ia, j) in y and (ib, j) in y:
                model.Add(y[ia, j] + y[ib, j] <= 1)

    # Maximize warmth for seniors/warmth-priority guests
    objective_terms = []
    for i in range(len(fam_ids)):
        wc = fam_warmth_count[i]
        if wc > 0:
            for j, t in enumerate(tables):
                if (i, j) in y:
                    objective_terms.append(wc * WARMTH_REWARDS[t.zone] * y[i, j])

    model.Maximize(sum(objective_terms))

    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = min(time_limit_sec, 1.5)
    solver.parameters.num_search_workers = 8

    start = time.perf_counter()
    status_code = solver.Solve(model)
    elapsed_ms = (time.perf_counter() - start) * 1000.0
    status_name = solver.StatusName(status_code)

    assignments: dict[str, str] = {}
    if status_code in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        for (i, j), var in y.items():
            if solver.BooleanValue(var):
                t_id = tables[j].id
                for g in families[fam_ids[i]]:
                    assignments[g.id] = t_id

    return status_name, assignments, elapsed_ms


def _greedy_warm_hint(
    tables: list[Table],
    guests: list[Guest],
    conflicts: list[Conflict],
    wheelchair_weight: int,
) -> dict[str, str]:
    """Fast greedy assignment used purely as a CP-SAT warm-start hint."""
    zone_rank = {"warm_indoor": 0, "moderate": 1, "chilly_door": 2}
    remaining = {t.id: t.capacity for t in tables}
    seated_at: dict[str, set[str]] = defaultdict(set)
    conflict_adj: dict[str, set[str]] = defaultdict(set)
    for c in conflicts:
        conflict_adj[c.guest_a_id].add(c.guest_b_id)
        conflict_adj[c.guest_b_id].add(c.guest_a_id)

    sorted_guests = sorted(
        guests,
        key=lambda g: (
            0 if g.needs_wheelchair else 1,
            0 if (g.age_group == "senior" or g.needs_warmth) else 1,
            g.family_id,
        ),
    )

    hint: dict[str, str] = {}
    ordered_tables = sorted(tables, key=lambda t: (zone_rank[t.zone], t.id))
    for g in sorted_guests:
        weight = wheelchair_weight if g.needs_wheelchair else 1
        for t in ordered_tables:
            if g.needs_wheelchair and not t.wheelchair_accessible:
                continue
            if remaining[t.id] < weight:
                continue
            if conflict_adj[g.id] & seated_at[t.id]:
                continue
            hint[g.id] = t.id
            remaining[t.id] -= weight
            seated_at[t.id].add(g.id)
            break
    return hint


def _solve_by_guests(
    tables: list[Table],
    guests: list[Guest],
    conflicts: list[Conflict],
    previous_assignments: dict[str, str] | None,
    time_limit_sec: float,
    wheelchair_weight: int,
) -> tuple[str, dict[str, str], float]:
    """Individual-guest CP-SAT model optimized for fast minimal-disruption re-solves."""
    model = cp_model.CpModel()
    guest_ids = [g.id for g in guests]
    guest_idx = {g.id: i for i, g in enumerate(guests)}
    num_tables = len(tables)
    table_idx = {t.id: j for j, t in enumerate(tables)}

    x: dict[tuple[int, int], cp_model.IntVar] = {}
    for i, g in enumerate(guests):
        for j, t in enumerate(tables):
            if g.needs_wheelchair and not t.wheelchair_accessible:
                continue
            x[i, j] = model.NewBoolVar(f"x_{i}_{j}")

    # Hard constraint 1: Every guest assigned to exactly 1 table
    for i in range(len(guests)):
        allowed_vars = [x[i, j] for j in range(num_tables) if (i, j) in x]
        if not allowed_vars:
            return "INFEASIBLE", {}, 0.0
        model.AddExactlyOne(allowed_vars)

    # Hard constraint 2: Table capacity
    for j, t in enumerate(tables):
        terms = [
            (wheelchair_weight if g.needs_wheelchair else 1) * x[i, j]
            for i, g in enumerate(guests)
            if (i, j) in x
        ]
        model.Add(sum(terms) <= t.capacity)

    # Hard constraint 3: Conflicts cannot share the same table
    for c in conflicts:
        if c.guest_a_id not in guest_idx or c.guest_b_id not in guest_idx:
            continue
        ia = guest_idx[c.guest_a_id]
        ib = guest_idx[c.guest_b_id]
        if ia == ib:
            continue
        for j in range(num_tables):
            if (ia, j) in x and (ib, j) in x:
                model.Add(x[ia, j] + x[ib, j] <= 1)

    objective_terms = []

    # 1. Warmth priority
    for i, g in enumerate(guests):
        if g.age_group == "senior" or g.needs_warmth:
            for j, t in enumerate(tables):
                if (i, j) in x:
                    objective_terms.append(WARMTH_REWARDS[t.zone] * x[i, j])

    # 2. Minimal disruption when previous_assignments is provided
    new_guest_families: dict[str, list[int]] = defaultdict(list)
    if previous_assignments:
        for i, g in enumerate(guests):
            prev_t = previous_assignments.get(g.id)
            if prev_t is not None and prev_t in table_idx:
                j = table_idx[prev_t]
                if (i, j) in x:
                    objective_terms.append(STABILITY_REWARD * x[i, j])
                    model.AddHint(x[i, j], 1)
            else:
                new_guest_families[g.family_id].append(i)
    else:
        # Provide a fast greedy hint so CP-SAT immediately has a feasible solution
        hint = _greedy_warm_hint(tables, guests, conflicts, wheelchair_weight)
        for g_id, t_id in hint.items():
            i = guest_idx[g_id]
            j = table_idx[t_id]
            if (i, j) in x:
                model.AddHint(x[i, j], 1)

    # 3. Family togetherness for newly added families (compact, zero blowup)
    for fam_id, member_indices in new_guest_families.items():
        if len(member_indices) < 2:
            continue
        for j in range(num_tables):
            present = [i for i in member_indices if (i, j) in x]
            if not present:
                continue
            fam_used = model.NewBoolVar(f"nfu_{fam_id}_{j}")
            for i in present:
                model.Add(x[i, j] <= fam_used)
            objective_terms.append(-FAMILY_TOGETHER_NEW_PENALTY * fam_used)

    model.Maximize(sum(objective_terms))

    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = time_limit_sec
    solver.parameters.num_search_workers = 8

    start = time.perf_counter()
    status_code = solver.Solve(model)
    elapsed_ms = (time.perf_counter() - start) * 1000.0
    status_name = solver.StatusName(status_code)

    assignments: dict[str, str] = {}
    if status_code in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        for (i, j), var in x.items():
            if solver.BooleanValue(var):
                assignments[guest_ids[i]] = tables[j].id

    return status_name, assignments, elapsed_ms


def solve_seating(
    tables: list[Table],
    guests: list[Guest],
    conflicts: list[Conflict],
    previous_assignments: dict[str, str] | None = None,
    time_limit_sec: float = 3.0,
) -> SeatingResult:
    """Solve wedding seating with OR-Tools CP-SAT."""
    total_capacity = sum(t.capacity for t in tables)
    demand_with_buffer = sum(2 if g.needs_wheelchair else 1 for g in guests)

    # Prefer 2 seat-slots per wheelchair user for floor space; fall back to 1 if tight.
    wheelchair_weight = 2 if demand_with_buffer <= total_capacity else 1

    def run_strategy(wc_weight: int) -> tuple[str, dict[str, str], float]:
        if previous_assignments is None:
            status, asgn, ms = _solve_by_families(
                tables, guests, conflicts, time_limit_sec, wc_weight
            )
            if status in ("OPTIMAL", "FEASIBLE") and asgn:
                return status, asgn, ms
            remaining = max(1.0, time_limit_sec - ms / 1000.0)
            status2, asgn2, ms2 = _solve_by_guests(
                tables, guests, conflicts, None, remaining, wc_weight
            )
            return status2, asgn2, ms + ms2
        return _solve_by_guests(
            tables, guests, conflicts, previous_assignments, time_limit_sec, wc_weight
        )

    status_name, assignments, elapsed_ms = run_strategy(wheelchair_weight)

    # If 2-slot wheelchair mode fails, retry cleanly with 1 seat-slot.
    if status_name not in ("OPTIMAL", "FEASIBLE") and wheelchair_weight == 2:
        wheelchair_weight = 1
        status_name, assignments, extra_ms = run_strategy(wheelchair_weight)
        elapsed_ms += extra_ms

    hard_violations = _count_hard_violations(
        assignments=assignments,
        tables=tables,
        guests=guests,
        conflicts=conflicts,
        wheelchair_weight=wheelchair_weight,
    )
    warmth_score = _compute_warmth_score(assignments, tables, guests)

    guest_map = {g.id: g for g in guests}
    moves: list[MoveRecord] = []
    if previous_assignments:
        for g_id, from_t in previous_assignments.items():
            to_t = assignments.get(g_id)
            if to_t is not None and to_t != from_t:
                g_name = guest_map[g_id].name if g_id in guest_map else g_id
                moves.append(
                    MoveRecord(
                        guest_id=g_id,
                        guest_name=g_name,
                        from_table=from_t,
                        to_table=to_t,
                    )
                )

    table_map = {t.id: t for t in tables}
    warm_seniors = sum(
        1
        for g in guests
        if (g.age_group == "senior" or g.needs_warmth)
        and assignments.get(g.id) in table_map
        and table_map[assignments[g.id]].zone == "warm_indoor"
    )
    total_warmth_need = sum(1 for g in guests if g.age_group == "senior" or g.needs_warmth)

    wc_note = (
        "2-slot wheelchair buffer"
        if wheelchair_weight == 2
        else "1-slot wheelchair packing (tight capacity)"
    )
    prefix = "Re-solved" if previous_assignments is not None else "Solved"
    move_part = f" Existing guests moved: {len(moves)}." if previous_assignments is not None else ""
    summary = (
        f"{prefix} ({status_name}) in {elapsed_ms:.0f} ms for {len(guests)} guests across "
        f"{len(tables)} tables ({wc_note}). Hard violations: {hard_violations}.{move_part} "
        f"Seniors/warmth-priority in warm zone: {warm_seniors}/{total_warmth_need} "
        f"(warmth score: {warmth_score})."
    )

    return SeatingResult(
        assignments=assignments,
        solve_time_ms=round(elapsed_ms, 2),
        status=status_name,
        hard_violations=hard_violations,
        warmth_score=warmth_score,
        moves=moves,
        summary=summary,
    )
