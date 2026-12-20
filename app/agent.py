import difflib
import json
import logging
import os
import re
from datetime import datetime, timezone
from typing import Any

import boto3
from dotenv import load_dotenv
from strands import Agent, tool

from app.data import generate_wedding_data
from app.models import Conflict, Guest, SeatingResult, Table
from app.solver import solve_seating

load_dotenv()

logger = logging.getLogger("shaadi_seating")
if not logger.handlers:
    logging.basicConfig(level=logging.INFO)


class WeddingState:
    """Shared in-memory wedding seating state with optional DynamoDB snapshotting."""

    def __init__(self) -> None:
        self.tables: list[Table] = []
        self.guests: list[Guest] = []
        self.conflicts: list[Conflict] = []
        self.current_result: SeatingResult | None = None
        self.version: int = 0
        self.history: list[str] = []
        self._memory_snapshots: list[dict[str, Any]] = []
        self._dynamo_endpoint: str | None = os.getenv("DYNAMODB_ENDPOINT") or None
        self._dynamo_table: str | None = os.getenv("AWS_DYNAMODB_TABLE") or None
        self._dynamo_notice_logged: bool = False

    def initialize(self, seed: int = 42) -> SeatingResult:
        """Reset to the deterministic wedding dataset and compute the initial seating plan."""
        tables, guests, conflicts = generate_wedding_data(seed=seed)
        self.tables = tables
        self.guests = guests
        self.conflicts = conflicts
        self.version = 1
        self.history = []
        self._memory_snapshots = []

        result = solve_seating(self.tables, self.guests, self.conflicts)
        self.current_result = result
        entry = (
            f"v{self.version}: Initial seating plan for {len(self.guests)} guests "
            f"({result.status}, {result.solve_time_ms:.0f} ms, {result.hard_violations} violations)"
        )
        self.history.append(entry)
        self.save_snapshot(event="initial_solve", note=entry)
        return result

    def save_snapshot(self, event: str, note: str) -> None:
        """Persist a seating snapshot to DynamoDB if configured, otherwise in memory."""
        if self.current_result is None:
            return
        snapshot = {
            "snapshot_id": f"v{self.version}",
            "version": self.version,
            "event": event,
            "note": note,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "guest_count": len(self.guests),
            "conflict_count": len(self.conflicts),
            "hard_violations": self.current_result.hard_violations,
            "warmth_score": self.current_result.warmth_score,
            "solve_time_ms": str(self.current_result.solve_time_ms),
            "assignments": json.dumps(self.current_result.assignments),
        }

        if self._dynamo_endpoint or self._dynamo_table:
            table_name = self._dynamo_table or "shaadi_seating_snapshots"
            try:
                kwargs: dict[str, Any] = {
                    "region_name": os.getenv("AWS_REGION", "us-east-1"),
                }
                if self._dynamo_endpoint:
                    kwargs["endpoint_url"] = self._dynamo_endpoint
                ddb = boto3.resource("dynamodb", **kwargs)
                ddb.Table(table_name).put_item(Item=snapshot)
                logger.info("DynamoDB: saved snapshot v%s to table '%s'", self.version, table_name)
                return
            except Exception as exc:
                logger.warning(
                    "DynamoDB save failed (%s); falling back to local in-memory snapshot.",
                    exc,
                )
        elif not self._dynamo_notice_logged:
            logger.info(
                "DynamoDB: local in-memory mode (set DYNAMODB_ENDPOINT for LocalStack/AWS)"
            )
            self._dynamo_notice_logged = True

        self._memory_snapshots.append(snapshot)


# Shared module-level state instance used by FastAPI and Strands tools.
state = WeddingState()


def _ensure_state() -> None:
    if state.current_result is None or not state.tables:
        state.initialize(seed=42)


def _find_closest_guest(name_query: str) -> Guest | None:
    """Find the closest matching guest by exact, substring, token, or fuzzy match."""
    q = name_query.strip().lower()
    if not q or not state.guests:
        return None

    # 1. Exact full name match
    for g in state.guests:
        if g.name.lower() == q:
            return g

    # 2. Substring match on full name
    for g in state.guests:
        if q in g.name.lower():
            return g

    # 3. Token overlap (prefer senior if query mentions "uncle"/"aunty"/"grandparent")
    q_tokens = set(re.findall(r"[a-z]+", q)) - {"uncle", "aunty", "aunt", "ji", "mr", "mrs", "ms"}
    if q_tokens:
        scored: list[tuple[int, int, Guest]] = []
        prefers_senior = any(w in q for w in ("uncle", "aunty", "aunt", "grandparent", "senior"))
        for g in state.guests:
            g_tokens = set(re.findall(r"[a-z]+", g.name.lower()))
            overlap = len(q_tokens & g_tokens)
            if overlap > 0:
                senior_bonus = 1 if (prefers_senior and g.age_group == "senior") else 0
                scored.append((overlap, senior_bonus, g))
        if scored:
            scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
            return scored[0][2]

    # 4. Fuzzy fallback
    names = [g.name for g in state.guests]
    matches = difflib.get_close_matches(name_query.strip(), names, n=1, cutoff=0.35)
    if matches:
        match_name = matches[0]
        return next(g for g in state.guests if g.name == match_name)

    return None


@tool
def add_late_rsvp_family(
    family_name: str,
    count: int,
    seniors: int = 0,
    wheelchairs: int = 0,
    children: int = 0,
) -> str:
    """Add a last-minute RSVP family, re-solve seating with minimal moves, and return a summary.

    Args:
        family_name: Surname or label for the late-RSVP family (e.g. "Malhotra").
        count: Total number of guests in the family.
        seniors: Number of seniors/grandparents needing warmth.
        wheelchairs: Number of guests needing wheelchair-accessible tables.
        children: Number of children in the family.
    """
    _ensure_state()
    count = max(1, int(count))
    seniors = max(0, min(int(seniors), count))
    children = max(0, min(int(children), count - seniors))
    wheelchairs = max(0, min(int(wheelchairs), count))

    clean_family = re.sub(r"[^A-Za-z0-9 ]+", "", family_name).strip() or "LateRSVP"
    clean_family = clean_family.title()

    next_guest_num = len(state.guests) + 1
    existing_families = {g.family_id for g in state.guests}
    fam_num = len(existing_families) + 1
    family_id = f"F{fam_num:02d}_LATE_{clean_family.upper().replace(' ', '')}"

    first_names_senior = ["Harish", "Savitri", "Ramnarayan", "Kamla", "Jagdish", "Pushpa"]
    first_names_adult = ["Vikram", "Suman", "Rohan", "Neha", "Karan", "Priya", "Amit", "Anjali"]
    first_names_child = ["Aryan", "Diya", "Vihaan", "Kavya", "Ishaan", "Riya"]

    new_guests: list[Guest] = []
    roles: list[str] = ["senior"] * seniors + ["child"] * children + ["adult"] * (count - seniors - children)

    # Prioritize assigning wheelchair needs to seniors/adults before children.
    wc_order = (
        [i for i, r in enumerate(roles) if r == "senior"]
        + [i for i, r in enumerate(roles) if r == "adult"]
        + [i for i, r in enumerate(roles) if r == "child"]
    )
    wc_set = set(wc_order[:wheelchairs])

    for i, role in enumerate(roles):
        if role == "senior":
            fname = first_names_senior[i % len(first_names_senior)]
        elif role == "child":
            fname = first_names_child[i % len(first_names_child)]
        else:
            fname = first_names_adult[i % len(first_names_adult)]

        needs_wc = i in wc_set
        needs_warmth = (role == "senior") or needs_wc
        new_guests.append(
            Guest(
                id=f"G{next_guest_num + i:03d}",
                name=f"{fname} {clean_family}",
                family_id=family_id,
                age_group=role,
                needs_wheelchair=needs_wc,
                needs_warmth=needs_warmth,
            )
        )

    prev_assignments = state.current_result.assignments if state.current_result else None
    state.guests.extend(new_guests)

    result = solve_seating(
        tables=state.tables,
        guests=state.guests,
        conflicts=state.conflicts,
        previous_assignments=prev_assignments,
    )
    state.current_result = result
    state.version += 1

    table_map = {t.id: t for t in state.tables}
    seated_tables = sorted({result.assignments.get(g.id, "Unassigned") for g in new_guests})
    table_desc = ", ".join(
        f"{tid} ({table_map[tid].name}, {table_map[tid].zone})" if tid in table_map else tid
        for tid in seated_tables
    )

    msg = (
        f"Added the {clean_family} late-RSVP family of {count} "
        f"({seniors} senior(s), {wheelchairs} wheelchair, {children} child(ren)). "
        f"Seated at: {table_desc}. "
        f"Existing guests moved: {len(result.moves)}. "
        f"Solved ({result.status}) in {result.solve_time_ms:.0f} ms with {result.hard_violations} hard violations."
    )
    state.history.append(f"v{state.version}: Late RSVP — {clean_family} ({count} guests, {len(result.moves)} moves)")
    state.save_snapshot(event="add_late_rsvp_family", note=msg)
    return msg


@tool
def add_guest_conflict(
    guest_a_name: str,
    guest_b_name: str,
    reason: str = "Family tension",
) -> str:
    """Add a seating conflict between two guests, re-solve with minimal moves, and return a summary.

    Args:
        guest_a_name: Name (or partial name) of the first guest.
        guest_b_name: Name (or partial name) of the second guest.
        reason: Brief explanation of why they must not share a table.
    """
    _ensure_state()
    ga = _find_closest_guest(guest_a_name)
    gb = _find_closest_guest(guest_b_name)

    if ga is None or gb is None:
        missing = guest_a_name if ga is None else guest_b_name
        return f"Could not find a guest matching '{missing}'."

    if ga.id == gb.id:
        # Pick another guest if both queries resolved to the same person
        alt = next((g for g in state.guests if g.id != ga.id and guest_b_name.lower() in g.name.lower()), None)
        if alt is None:
            return f"Both names matched the same guest ({ga.name}). Please specify two distinct guests."
        gb = alt

    existing = {
        (min(c.guest_a_id, c.guest_b_id), max(c.guest_a_id, c.guest_b_id))
        for c in state.conflicts
    }
    pair = (min(ga.id, gb.id), max(ga.id, gb.id))
    if pair not in existing:
        state.conflicts.append(
            Conflict(guest_a_id=ga.id, guest_b_id=gb.id, reason=reason.strip() or "Family tension")
        )

    prev_assignments = state.current_result.assignments if state.current_result else None
    result = solve_seating(
        tables=state.tables,
        guests=state.guests,
        conflicts=state.conflicts,
        previous_assignments=prev_assignments,
    )
    state.current_result = result
    state.version += 1

    ta = result.assignments.get(ga.id, "?")
    tb = result.assignments.get(gb.id, "?")
    msg = (
        f"Added conflict: {ga.name} ({ga.id}) vs {gb.name} ({gb.id}) — {reason}. "
        f"They are now seated separately at {ta} and {tb}. "
        f"Existing guests moved: {len(result.moves)}. "
        f"Solved ({result.status}) in {result.solve_time_ms:.0f} ms with {result.hard_violations} hard violations."
    )
    state.history.append(f"v{state.version}: Conflict — {ga.name} vs {gb.name} ({len(result.moves)} moves)")
    state.save_snapshot(event="add_guest_conflict", note=msg)
    return msg


@tool
def get_seating_metrics() -> str:
    """Return current guest count, warm-table senior coverage, hard violations, and version number."""
    _ensure_state()
    result = state.current_result
    assert result is not None
    table_map = {t.id: t for t in state.tables}
    warm_need = [g for g in state.guests if g.age_group == "senior" or g.needs_warmth]
    warm_placed = sum(
        1
        for g in warm_need
        if result.assignments.get(g.id) in table_map
        and table_map[result.assignments[g.id]].zone == "warm_indoor"
    )
    return (
        f"Version v{state.version} | Guests: {len(state.guests)} | Tables: {len(state.tables)} | "
        f"Conflicts: {len(state.conflicts)} | Warm-table senior/warmth coverage: {warm_placed}/{len(warm_need)} | "
        f"Hard violations: {result.hard_violations} | Warmth score: {result.warmth_score}"
    )


def _extract_number_before(text: str, keywords: list[str]) -> int:
    for kw in keywords:
        match = re.search(rf"(\d+)\s+(?:\w+\s+)?{kw}", text, re.IGNORECASE)
        if match:
            return int(match.group(1))
    return 0


def _parse_and_execute_offline(message: str, trace: list[str]) -> str:
    """Deterministic regex/keyword fallback calling the exact same Strands @tool functions."""
    text = message.strip()
    lower = text.lower()

    # Intent 1: Late RSVP / adding a family
    rsvp_keywords = ("rsvp", "late", "family", "add ", "joining", "arriving", "coming")
    conflict_keywords = ("keep ", "away from", "conflict", "feud", "fight", "dispute", "separate", "apart", "argument")

    is_conflict = any(kw in lower for kw in ("away from", "conflict", "feud", "fight", "dispute", "separate", "apart", "argument"))
    is_rsvp = any(kw in lower for kw in ("rsvp", "late", "family of", "guests", "grandparent", "wheelchair", "joining"))

    replies: list[str] = []

    if is_rsvp and not (is_conflict and "rsvp" not in lower and "family of" not in lower):
        # Extract family name
        fam_match = re.search(
            r"(?:the\s+)?([A-Z][a-zA-Z]+)\s+family",
            text,
        ) or re.search(
            r"family\s+(?:named\s+|of\s+)?([A-Z][a-zA-Z]+)",
            text,
        ) or re.search(
            r"add\s+(?:\d+\s+)?([A-Z][a-zA-Z]+)",
            text,
        )
        family_name = fam_match.group(1) if fam_match else "Guest"

        # Extract total count
        count_match = (
            re.search(r"family\s+of\s+(\d+)", lower)
            or re.search(r"(\d+)\s+(?:new\s+|late\s+)?(?:guests|people|members|relatives)", lower)
            or re.search(r"\badd\s+(\d+)\b", lower)
        )
        seniors = _extract_number_before(lower, ["seniors?", "grandparents?", "elders?", "dadi", "dada", "nani", "nana"])
        wheelchairs = _extract_number_before(lower, ["wheelchairs?", "wheelchair users?"])
        children = _extract_number_before(lower, ["child(?:ren)?", "kids?"])

        # Handle singular phrasing like "a grandparent" or "a wheelchair"
        if seniors == 0 and re.search(r"\b(?:a|one)\s+(?:senior|grandparent|elder)\b", lower):
            seniors = 1
        if wheelchairs == 0 and re.search(r"\b(?:a|one)\s+wheelchair\b", lower):
            wheelchairs = 1
        if children == 0 and re.search(r"\b(?:a|one)\s+(?:child|kid)\b", lower):
            children = 1

        count = int(count_match.group(1)) if count_match else max(1, seniors + children + wheelchairs)
        count = max(count, seniors + children)

        trace.append(
            f"Tool invoked: add_late_rsvp_family(family_name='{family_name}', count={count}, "
            f"seniors={seniors}, wheelchairs={wheelchairs}, children={children})"
        )
        replies.append(
            add_late_rsvp_family(
                family_name=family_name,
                count=count,
                seniors=seniors,
                wheelchairs=wheelchairs,
                children=children,
            )
        )
        if state.current_result:
            trace.append(
                f"CP-SAT re-solved in {state.current_result.solve_time_ms:.0f} ms "
                f"({len(state.current_result.moves)} existing guest(s) moved)"
            )

    if is_conflict:
        pair_match = (
            re.search(r"keep\s+(.+?)\s+away\s+from\s+(.+?)(?:\s+(?:due to|because|over|for|-)\s+(.+))?$", text, re.IGNORECASE)
            or re.search(r"separate\s+(.+?)\s+(?:and|from)\s+(.+?)(?:\s+(?:due to|because|over|for|-)\s+(.+))?$", text, re.IGNORECASE)
            or re.search(r"(.+?)\s+(?:vs\.?|and)\s+(.+?)\s+(?:are fighting|have a feud|had a fight|dispute|argument|conflict)(?:\s+over\s+(.+))?", text, re.IGNORECASE)
        )
        if pair_match:
            guest_a = pair_match.group(1).strip(" .,:;")
            guest_b = pair_match.group(2).strip(" .,:;")
            reason = (pair_match.group(3) or "Reported family tension").strip(" .,:;")
            trace.append(
                f"Tool invoked: add_guest_conflict(guest_a_name='{guest_a}', guest_b_name='{guest_b}', reason='{reason}')"
            )
            replies.append(add_guest_conflict(guest_a_name=guest_a, guest_b_name=guest_b, reason=reason))
            if state.current_result:
                trace.append(
                    f"CP-SAT re-solved in {state.current_result.solve_time_ms:.0f} ms "
                    f"({len(state.current_result.moves)} existing guest(s) moved)"
                )

    if not replies:
        if any(w in lower for w in ("metric", "status", "summary", "how many", "score", "violation", "warm")):
            trace.append("Tool invoked: get_seating_metrics()")
            replies.append(get_seating_metrics())
        else:
            trace.append("Tool invoked: get_seating_metrics() (no specific chaos action detected)")
            metrics = get_seating_metrics()
            replies.append(
                "I couldn't parse a specific late-RSVP or conflict change from that message. "
                "Try e.g. 'The Malhotra family of 5 just RSVPed late with 1 grandparent and 1 wheelchair' "
                "or 'Keep Sharma Uncle away from Verma Uncle due to property dispute'. "
                f"Current status: {metrics}"
            )

    return "\n".join(replies)


def handle_chaos_message(message: str) -> dict[str, Any]:
    """Process a natural-language wedding chaos update using Strands Agent (with offline fallback)."""
    _ensure_state()
    trace: list[str] = ["Strands Agent received prompt"]

    has_aws_creds = bool(os.getenv("AWS_ACCESS_KEY_ID") or os.getenv("AWS_PROFILE"))
    reply: str | None = None

    if has_aws_creds:
        trace.append("Attempting AWS Bedrock Strands Agent orchestration")
        try:
            agent = Agent(
                tools=[add_late_rsvp_family, add_guest_conflict, get_seating_metrics],
                system_prompt=(
                    "You are the Shaadi Seating Solver coordinator. Use the provided tools to handle "
                    "last-minute RSVPs, guest conflicts, or seating metrics requests. Be concise."
                ),
            )
            agent_response = agent(message)
            reply = str(agent_response)
            trace.append("AWS Bedrock Strands Agent completed")
            if state.current_result:
                trace.append(f"Latest CP-SAT result: {state.current_result.status} ({state.current_result.solve_time_ms:.0f} ms)")
        except Exception as exc:
            logger.warning("Bedrock Strands Agent failed (%s); falling back to local parser.", exc)
            trace.append(f"Bedrock unavailable ({type(exc).__name__}); using local Strands tool fallback")

    if reply is None:
        if not has_aws_creds:
            trace.append("Offline mode: using local intent parser with Strands @tool functions")
        reply = _parse_and_execute_offline(message, trace)

    assert state.current_result is not None
    return {
        "reply": reply,
        "trace": trace,
        "result": state.current_result.model_dump(),
        "version": state.version,
    }
