from hashlib import sha256
import json
import re

from .engine import Need, evaluate
from .schedules import MAX_MINUTE, Span, integer


REF = re.compile(r"[a-zA-Z0-9_-]{1,48}")


def key_for(prefix, *values):
    data = json.dumps(values, ensure_ascii=False).encode()
    return prefix + "-" + sha256(data).hexdigest()[:35]


def reserve(payload, rows, policy, context):
    actor = context["actor"]
    carrier = policy["carrier_by_actor"].get(actor)
    if carrier is None:
        raise ValueError("actor is not mapped to a carrier")
    job_key = payload.get("arrival_ref")
    query = payload.get("request")
    if not isinstance(job_key, str) or not REF.fullmatch(job_key) or not isinstance(query, dict):
        raise ValueError("arrival reference and dock request are required")
    selection = payload.get("slot")
    identifier = key_for("arrival", carrier, job_key)
    prior = next((row for row in rows if row["id"] == identifier), None)
    earliest = integer(payload.get("expected_start"), "offered start", 0, MAX_MINUTE)
    if prior is not None:
        if prior["request"] != query or prior["slot"] != selection or prior["start"] != earliest:
            raise ValueError("arrival reference was already used for a different slot or payload")
        return {"response": {"id": identifier, "status": prior["status"], "start": prior["start"], "end": prior["end"], "replayed": True}}
    requested = Need.parse(query, policy)
    option = next((item for item in evaluate(query, rows, policy, context)["items"] if item["id"] == selection), None)
    if option is None or option["start"] != earliest:
        raise ValueError("offered dock interval changed; search again")
    stored = {"id": identifier, "kind": "reservation", "lane": option["lane"], "zone": option["zone"], "slot": selection,
              "carrier": carrier, "request": query, "start": option["start"], "end": option["end"],
              "status": "reserved", "minutes_as_of": requested.minute, "as_of_generation": context["generation"]}
    return {"changes": [stored], "response": {"id": identifier, "slot": selection, "status": stored["status"],
                                              "start": stored["start"], "end": stored["end"]}}


def blackout(payload, rows):
    lane = payload.get("lane")
    if not any(row.get("kind") == "slot" and row.get("lane") == lane for row in rows):
        raise ValueError("unknown dock lane")
    span = Span.parse(payload.get("start"), payload.get("end"))
    reference = payload.get("ref")
    if not isinstance(reference, str) or not REF.fullmatch(reference):
        raise ValueError("maintenance reference is required")
    identifier = key_for("blackout", lane, reference)
    blocked = {"id": identifier, "kind": "blackout", "lane": lane, "start": span.start, "end": span.end, "state": "active"}
    old = next((row for row in rows if row["id"] == identifier), None)
    if old is not None and old != blocked:
        raise ValueError("maintenance reference describes a different interval")
    if old is not None:
        return {"response": {"id": identifier, "newly_displaced": []}}
    affected = []
    for row in rows:
        if row.get("kind") == "reservation" and row.get("lane") == lane and row.get("status") == "reserved":
            try:
                overlap = span.intersects(Span.parse(row.get("start"), row.get("end")))
            except ValueError:
                overlap = True
            if overlap:
                affected.append({**row, "status": "displaced", "blackout": identifier})
    return {"changes": [blocked, *affected], "response": {"id": identifier, "newly_displaced": [row["id"] for row in affected]}}


def apply(command, payload, records, policy, context):
    if command == "reserve_dock":
        return reserve(payload, records, policy, context)
    if command == "apply_blackout":
        return blackout(payload, records)
    current = next((row for row in records if row.get("kind") == "reservation" and row["id"] == payload.get("id")), None)
    carrier = policy["carrier_by_actor"].get(context["actor"])
    if current is None or command == "cancel_dock" and current["carrier"] != carrier:
        raise ValueError("reservation unavailable")
    status = current["status"]
    if command == "cancel_dock":
        if status == "completed":
            raise ValueError("completed unload cannot be cancelled")
        return {"changes": [] if status == "cancelled" else [{**current, "status": "cancelled"}],
                "response": {"id": current["id"], "status": "cancelled"}}
    if command == "complete_unload":
        finish = integer(payload.get("finished_at"), "finish time", current["start"], MAX_MINUTE)
        if status == "completed" and current["finished_at"] == finish:
            return {"response": {"id": current["id"], "status": status, "on_time": current["on_time"]}}
        if status != "reserved":
            raise ValueError("only active reservations may be completed")
        done = {**current, "status": "completed", "finished_at": finish, "on_time": finish <= current["end"]}
        return {"changes": [done], "response": {"id": current["id"], "status": done["status"], "on_time": done["on_time"]}}
    raise ValueError("unknown dock operation")
