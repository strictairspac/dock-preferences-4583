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


def occupied_intervals(rows, lane):
    results = []
    for row in rows:
        if row.get("lane") != lane:
            continue
        blocks = row.get("kind") == "blackout" and row.get("state") == "active"
        reserves = row.get("kind") == "reservation" and row.get("status") in ("reserved", "displaced")
        completed = row.get("kind") == "reservation" and row.get("status") == "completed"
        if blocks or reserves or completed:
            try:
                start, end = row.get("start"), row.get("end")
                if completed:
                    finish = integer(row.get("finished_at"), "finish minute", 0, MAX_MINUTE)
                    if finish == start:
                        continue
                    end = finish
                results.append(Span.parse(start, end))
            except ValueError:
                # Capacity records with unreadable edges cannot safely expose this lane.
                return [Span(0, MAX_MINUTE)]
    return results


def preference(rows, carrier, zone, time, policy):
    lookback = integer(policy["lookback_minutes"], "lookback", 1, MAX_MINUTE)
    span = integer(policy["decay_window"], "recency window", 1, lookback)
    shrinkage = integer(policy["shrinkage"], "shrinkage", 1, 100)
    if carrier is None:
        return Fraction(1, 2), 0
    hits, support, weight_total = Fraction(shrinkage, 2), 0, Fraction(shrinkage)
    for row in rows:
        if (row.get("kind") != "reservation" or row.get("status") != "completed" or row.get("carrier") != carrier
                or row.get("zone") != zone or type(row.get("finished_at")) is not int or type(row.get("on_time")) is not bool):
            continue
        age = time - row["finished_at"]
        if not 0 <= age <= lookback:
            continue
        weight = Fraction(span, span + age)
        hits += weight * int(row["on_time"])
        weight_total += weight
        support += 1
    return hits / weight_total, support
