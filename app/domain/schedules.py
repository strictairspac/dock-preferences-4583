from dataclasses import dataclass
from fractions import Fraction


MAX_MINUTE = 60 * 24 * 14


def integer(value, field, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"invalid {field}")
    return value


@dataclass(frozen=True)
class Span:
    start: int
    end: int

    @classmethod
    def parse(cls, start, end):
        left = integer(start, "start minute", 0, MAX_MINUTE)
        right = integer(end, "end minute", 0, MAX_MINUTE)
        if left >= right:
            raise ValueError("window ends before or at its start")
        return cls(left, right)

    def intersects(self, other):
        return self.start < other.end and other.start < self.end


def first_gap(start, end, duration, occupied):
    cursor = start
    for span in sorted(occupied, key=lambda item: (item.start, item.end)):
        if span.end <= cursor:
            continue
        if cursor + duration <= span.start:
            break
        cursor = max(cursor, span.end)
    return Span(cursor, cursor + duration) if cursor + duration <= end else None


def occupancy_index(rows):
    """Group occupying intervals by lane once so each slot does not rescan every receipt."""
    spans, dirty = {}, set()
    for row in rows:
        kind = row.get("kind")
        blocks = kind == "blackout" and row.get("state") == "active"
        reserves = kind == "reservation" and row.get("status") in ("reserved", "displaced")
        completed = kind == "reservation" and row.get("status") == "completed"
        if not blocks and not reserves and not completed:
            continue
        lane = row.get("lane")
        if not isinstance(lane, str) or lane in dirty:
            continue
        try:
            start, end = row.get("start"), row.get("end")
            if completed:
                finish = integer(row.get("finished_at"), "finish minute", 0, MAX_MINUTE)
                if finish == start:
                    continue
                end = finish
            spans.setdefault(lane, []).append(Span.parse(start, end))
        except ValueError:
            # Capacity records with unreadable edges cannot safely expose this lane.
            spans.pop(lane, None)
            dirty.add(lane)
    blocked = [Span(0, MAX_MINUTE)]
    for lane in dirty:
        spans[lane] = blocked
    return spans


def occupied_intervals(rows, lane):
    return occupancy_index(rows).get(lane, [])


def preference(rows, carrier, zone, time, policy):
    lookback = integer(policy["lookback_minutes"], "lookback", 1, MAX_MINUTE)
    span = integer(policy["decay_window"], "recency window", 1, lookback)
    shrinkage = integer(policy["shrinkage"], "shrinkage", 1, 100)
    # Personal receipts use recency weighting plus shrinkage, exactly as before. A carrier with
    # no receipts of its own (a new team, or an actor outside the mapping) is instead scored on
    # the on-time proportion of the completed receipts currently published for that zone. The
    # pool uses every published receipt that had already finished by the query's as-of minute,
    # so each zone reports its own evidence-based rate rather than one shared constant, and no
    # receipt from the future ever leaks in. Both paths read only the published snapshot, so
    # drafts, rolled-back evidence and unreleased concurrent writes never contribute.
    personal_hits, personal_support, personal_weight = Fraction(0), 0, Fraction(0)
    pooled_hits, pooled_support = 0, 0
    for row in rows:
        if (row.get("kind") != "reservation" or row.get("status") != "completed" or row.get("zone") != zone
                or type(row.get("finished_at")) is not int or type(row.get("on_time")) is not bool):
            continue
        age = time - row["finished_at"]
        if age < 0:
            continue
        pooled_hits += int(row["on_time"])
        pooled_support += 1
        if age > lookback or carrier is None or row.get("carrier") != carrier:
            continue
        weight = Fraction(span, span + age)
        personal_hits += weight * int(row["on_time"])
        personal_weight += weight
        personal_support += 1
    if personal_support:
        return (personal_hits + Fraction(shrinkage, 2)) / (personal_weight + shrinkage), personal_support
    if pooled_support:
        return Fraction(pooled_hits, pooled_support), pooled_support
    return Fraction(1, 2), 0
