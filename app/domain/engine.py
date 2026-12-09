from collections import Counter
from dataclasses import dataclass

from .schedules import MAX_MINUTE, Span, first_gap, integer, occupied_intervals, preference


@dataclass(frozen=True)
class Need:
    earliest: int
    latest: int
    truck_cm: int
    pallets: int
    thermal: str
    minute: int

    @classmethod
    def parse(cls, query, policy):
        minute = integer(query.get("minute"), "as-of minute", 0, MAX_MINUTE)
        span = Span.parse(query.get("eta"), query.get("close"))
        thermal = query.get("temperature")
        if thermal not in policy["valid_temperatures"]:
            raise ValueError("unknown cargo temperature class")
        return cls(max(span.start, minute), span.end, integer(query.get("truck_cm"), "truck length", 100, 3000),
                   integer(query.get("pallets"), "pallet count", 1, 300), thermal, minute)


def get_window(row, need, policy):
    if row.get("state") != "open" or row.get("temperature") != need.thermal:
        return None, "unavailable_temperature"
    if not all(isinstance(row.get(field), str) and row[field] for field in ("lane", "zone")):
        raise ValueError("invalid dock location")
    if integer(row.get("max_cm"), "clearance", 100, 3000) < need.truck_cm:
        return None, "truck_too_long"
    shift = Span.parse(row.get("start"), row.get("end"))
    rate = integer(row.get("pallets_per_hour"), "pallet rate", 1, 300)
    turnaround = integer(policy["turnaround_minutes"], "turnaround", 0, 120)
    return (max(need.earliest, shift.start), min(need.latest, shift.end), -(-(need.pallets * 60) // rate) + turnaround), None


def evaluate(query, records, policy, context):
    need = Need.parse(query, policy)
    carrier = policy["carrier_by_actor"].get(context["actor"])
    occupied, preferences = {}, {}
    excluded = Counter()
    ranked = []
    for row in records:
        if row.get("kind") != "slot":
            continue
        try:
            window, reason = get_window(row, need, policy)
        except ValueError:
            excluded["invalid_slot"] += 1
            continue
        if reason:
            excluded[reason] += 1
            continue
        lane, zone = row["lane"], row["zone"]
        if lane not in occupied:
            occupied[lane] = occupied_intervals(records, lane)
        fit = first_gap(*window, occupied[lane])
        if fit is None:
            excluded["no_free_interval"] += 1
            continue
        if zone not in preferences:
            preferences[zone] = preference(records, carrier, zone, need.minute, policy)
        probability, support = preferences[zone]
        weight = integer(policy["preference_minutes"], "preference strength", 0, 480)
        choice = {"id": row["id"], "lane": lane, "zone": zone, "start": fit.start, "end": fit.end,
                  "wait_minutes": fit.start - need.earliest, "on_time_basis_points": round(probability * 10000),
                  "evidence_count": support}
        ranked.append((fit.end - weight * probability, fit.start, row["id"], choice))
    ranked.sort(key=lambda item: item[:3])
    return {"items": [item[-1] for item in ranked[:10]], "excluded": dict(sorted(excluded.items())),
            "personalized": carrier is not None}
