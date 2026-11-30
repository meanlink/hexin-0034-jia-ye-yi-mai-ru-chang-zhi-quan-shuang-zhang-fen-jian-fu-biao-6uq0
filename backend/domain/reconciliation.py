from collections import Counter

from core.errors import DomainError
from domain import decks, groups, passages, runs


def balance(conn, run):
    deck = decks.find(conn, run["deck_code"])
    readings = passages.entries_with_scores(conn, run["code"])
    witnessed = conn.execute(
        "SELECT feed_index,stub_serial FROM witnessed_stubs WHERE run_code=%s ORDER BY stub_serial",
        (run["code"],),
    ).fetchall()
    ledger = groups.active_ledger(conn, run["code"])
    grouped = {member["feed_index"] for group in ledger for member in group["members"]}
    serials = [p["leading_serial"] for p in readings
               if p["disposition"] == "single" and p["feed_index"] not in grouped]
    # An individual restamp only posts to the ledger while its passage is not
    # part of a group; once grouped, the group's own restamp is authoritative.
    serials.extend(row["stub_serial"] for row in witnessed if row["feed_index"] not in grouped)
    # Each confirmed re-reading group posts to the ledger exactly once.  A group
    # whose physical count was taken uses that count; a group of only-single
    # readings falls back to the distinct scanned serials of the whole group.
    # A group whose every restamp was voided has been withdrawn: it is no longer
    # in the active ledger and its members were already counted individually.
    unverified_groups = []
    for group in ledger:
        restamp = group["current_restamp"]
        members = group["members"]
        if restamp is not None:
            serials.extend(restamp["serials"])
        elif any(member["disposition"] == "suspect" for member in members):
            unverified_groups.append(group["group"]["id"])
        else:
            serials.extend(sorted({member["leading_serial"] for member in members}))
    counts = Counter(serials)
    target = set(range(deck["first_serial"], deck["last_serial"] + 1))
    return {"expected_count": len(target), "observed_count": len(serials),
            "missing_serials": sorted(target - counts.keys()),
            "duplicate_serials": sorted(serial for serial, count in counts.items() if count > 1),
            "unverified_indices": [p["feed_index"] for p in readings
                                   if p["disposition"] == "suspect" and p["physical_count"] is None
                                   and p["feed_index"] not in grouped],
            "unverified_groups": unverified_groups,
            "groups": [{"id": group["group"]["id"],
                        "feed_indices": [member["feed_index"] for member in group["members"]],
                        "restamp_id": group["current_restamp"]["id"]
                        if group["current_restamp"] is not None else None}
                       for group in ledger]}


def release(conn, code, actor):
    run = runs.find(conn, code, lock=True)
    if run["state"] != "scored" or run["submitted_by"] == actor:
        raise DomainError(409, "Independent release requires a scored unreleased run")
    overview = balance(conn, run)
    if overview["unverified_indices"] or overview["unverified_groups"]:
        raise DomainError(409, "Every suspect passage needs a physical restamp before release")
    if overview["missing_serials"] or overview["duplicate_serials"]:
        raise DomainError(409, "A serial is duplicated or missing from the print span")
    released = conn.execute(
        "UPDATE feeder_runs SET state='released',released_by=%s,released_at=now() WHERE code=%s RETURNING *",
        (actor, code),
    ).fetchone()
    return {**released, "reconciliation": overview}
