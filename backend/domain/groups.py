from core.errors import DomainError
from domain import decks, runs

# A "re-reading group" records a supervisor's confirmation that several feeder
# passages are the same physical stack read again after a paper-jam reset.
#
# Only an explicit confirmation groups readings; matching serials alone still
# count separately.  Membership and restamps are historical: withdrawing a
# confirmation marks the group, its members and its restamp as void instead of
# deleting them, so the original readings stay traceable.

UNSEALED = ("scored",)


def _group(conn, code, group_id, *, lock=False):
    query = "SELECT * FROM reading_groups WHERE id=%s AND run_code=%s"
    if lock:
        query += " FOR UPDATE"
    row = conn.execute(query, (group_id, code)).fetchone()
    if row is None:
        raise DomainError(404, "Reading group not found")
    return row


def detail(conn, code, group_id):
    return render(conn, _group(conn, code, group_id))


def _restamp_views(conn, group_ids):
    if not group_ids:
        return {}
    rests = conn.execute(
        "SELECT * FROM group_restamps WHERE group_id = ANY(%s) ORDER BY id", (group_ids,),
    ).fetchall()
    stubs = {}
    if rests:
        rows = conn.execute(
            "SELECT restamp_id, stub_serial FROM group_witnessed_stubs "
            "WHERE restamp_id = ANY(%s) ORDER BY restamp_id, stub_serial",
            ([rest["id"] for rest in rests],),
        ).fetchall()
        for row in rows:
            stubs.setdefault(row["restamp_id"], []).append(row["stub_serial"])
    views = {}
    for rest in rests:
        views.setdefault(rest["group_id"], []).append({**rest, "serials": stubs.get(rest["id"], [])})
    return views


def _members(conn, group_id):
    return conn.execute(
        "SELECT m.feed_index,m.added_at,m.removed_at,p.leading_serial,p.thickness_um,p.transmission_pct,"
        "c.double_probability,c.disposition "
        "FROM reading_group_members m "
        "JOIN feeder_passages p ON p.run_code=m.run_code AND p.feed_index=m.feed_index "
        "LEFT JOIN passage_classifications c ON c.run_code=p.run_code AND c.feed_index=p.feed_index "
        "WHERE m.group_id=%s ORDER BY m.feed_index", (group_id,),
    ).fetchall()


def _current(restamps):
    return next((rest for rest in restamps if rest["voided_at"] is None), None)


def render(conn, group):
    restamps = _restamp_views(conn, [group["id"]]).get(group["id"], [])
    return {"group": group, "members": _members(conn, group["id"]),
            "restamps": restamps, "current_restamp": _current(restamps)}


def active_membership(conn, run_code, feed_index):
    return conn.execute(
        "SELECT g.* FROM reading_group_members m JOIN reading_groups g ON g.id=m.group_id "
        "WHERE m.run_code=%s AND m.feed_index=%s AND m.removed_at IS NULL",
        (run_code, feed_index),
    ).fetchone()


def confirm(conn, code, indices, actor):
    run = runs.find(conn, code, lock=True)
    if run["state"] not in UNSEALED:
        raise DomainError(409, "Re-reading groups can only be confirmed before the box is sealed")
    known = conn.execute(
        "SELECT feed_index FROM feeder_passages WHERE run_code=%s AND feed_index = ANY(%s)",
        (code, indices),
    ).fetchall()
    if len(known) != len(indices):
        raise DomainError(409, "A passage to group does not belong to this feeder run")
    busy = conn.execute(
        "SELECT feed_index FROM reading_group_members "
        "WHERE run_code=%s AND feed_index = ANY(%s) AND removed_at IS NULL",
        (code, indices),
    ).fetchall()
    if busy:
        raise DomainError(409, "A passage already belongs to an active re-reading group")
    group = conn.execute(
        "INSERT INTO reading_groups(run_code,confirmed_by) VALUES (%s,%s) RETURNING *", (code, actor),
    ).fetchone()
    for index in sorted(indices):
        conn.execute(
            "INSERT INTO reading_group_members(group_id,run_code,feed_index) VALUES (%s,%s,%s)",
            (group["id"], code, index),
        )
    # Any earlier single-passage restamp is kept for the audit trail but is
    # superseded while the group is active: the balance ignores per-passage
    # restamps of grouped members and uses the group restamp instead.  If the
    # group is withdrawn, the original per-passage evidence resurfaces.
    return render(conn, group)


def restamp(conn, code, group_id, serials, actor):
    run = runs.find(conn, code, lock=True)
    if run["state"] != "scored" or run["submitted_by"] == actor:
        raise DomainError(409, "Group restamping requires a different verifier after the optical sort")
    group = _group(conn, code, group_id, lock=True)
    if group["withdrawn_at"] is not None:
        raise DomainError(409, "Re-reading group has been withdrawn")
    members = _members(conn, group_id)
    if not any(member["disposition"] == "suspect" for member in members):
        raise DomainError(409, "Only a group with a suspect reading needs a physical restamp")
    deck = decks.find(conn, run["deck_code"])
    if any(not decks.in_span(deck, serial) for serial in serials):
        raise DomainError(409, "A witnessed serial is outside the print batch")
    if {member["leading_serial"] for member in members} - set(serials):
        raise DomainError(409, "Physical restamp has to include every scanned leading serial in the group")
    # One physical check settles the whole group; when it is replaced the older
    # row is voided, and the group posts to the ledger exactly once.
    conn.execute(
        "UPDATE group_restamps SET voided_at=now(),voided_by=%s "
        "WHERE group_id=%s AND voided_at IS NULL", (actor, group_id),
    )
    evidence = conn.execute(
        "INSERT INTO group_restamps(group_id,run_code,verifier_id,physical_count) "
        "VALUES (%s,%s,%s,%s) RETURNING *", (group_id, code, actor, len(serials)),
    ).fetchone()
    for serial in serials:
        conn.execute(
            "INSERT INTO group_witnessed_stubs(restamp_id,stub_serial) VALUES (%s,%s)",
            (evidence["id"], serial),
        )
    return {**render(conn, group), "restamp": {**evidence, "serials": sorted(serials)}}


def withdraw(conn, code, group_id, request_key, actor):
    # The run row serialises withdrawal against release.  If withdrawal wins the
    # race, release later validates the post-split ledger; if release wins, the
    # box is sealed and this withdrawal is rejected.
    run = runs.find(conn, code, lock=True)
    if request_key is not None:
        replayed = conn.execute(
            "SELECT * FROM reading_group_withdrawals WHERE run_code=%s AND request_key=%s",
            (code, request_key),
        ).fetchone()
        if replayed is not None:
            if replayed["group_id"] != group_id:
                raise DomainError(409, "Withdrawal key was already used for another re-reading group")
            return {**render(conn, _group(conn, code, group_id)),
                    "replayed": True, "withdrawal": replayed}
    group = _group(conn, code, group_id, lock=True)
    # A retry is a replay, not a second split: an already-withdrawn group is
    # reported as it stands without touching membership or restamps again.
    if group["withdrawn_at"] is not None:
        prior = conn.execute(
            "SELECT * FROM reading_group_withdrawals WHERE group_id=%s ORDER BY id LIMIT 1",
            (group_id,),
        ).fetchone()
        return {**render(conn, group), "replayed": True, "withdrawal": prior}
    if run["state"] not in UNSEALED:
        raise DomainError(409, "Withdrawal is only accepted before the box is sealed")
    conn.execute(
        "UPDATE group_restamps SET voided_at=now(),voided_by=%s "
        "WHERE group_id=%s AND voided_at IS NULL", (actor, group_id),
    )
    conn.execute(
        "UPDATE reading_group_members SET removed_at=now() "
        "WHERE group_id=%s AND removed_at IS NULL", (group_id,),
    )
    group = conn.execute(
        "UPDATE reading_groups SET withdrawn_at=now(),withdrawn_by=%s WHERE id=%s RETURNING *",
        (actor, group_id),
    ).fetchone()
    withdrawal = None
    if request_key is not None:
        withdrawal = conn.execute(
            "INSERT INTO reading_group_withdrawals(group_id,run_code,request_key,actor_id) "
            "VALUES (%s,%s,%s,%s) RETURNING *", (group_id, code, request_key, actor),
        ).fetchone()
    return {**render(conn, group), "replayed": False, "withdrawal": withdrawal}


def active_ledger(conn, run_code):
    """Active groups with their members and current group-level restamp."""
    groups = conn.execute(
        "SELECT * FROM reading_groups WHERE run_code=%s AND withdrawn_at IS NULL ORDER BY id",
        (run_code,),
    ).fetchall()
    if not groups:
        return []
    members = conn.execute(
        "SELECT m.group_id,m.feed_index,p.leading_serial,c.disposition "
        "FROM reading_group_members m "
        "JOIN feeder_passages p ON p.run_code=m.run_code AND p.feed_index=m.feed_index "
        "LEFT JOIN passage_classifications c ON c.run_code=p.run_code AND c.feed_index=p.feed_index "
        "WHERE m.run_code=%s AND m.removed_at IS NULL ORDER BY m.group_id,m.feed_index",
        (run_code,),
    ).fetchall()
    restamps = _restamp_views(conn, [group["id"] for group in groups])
    return [{"group": group,
             "members": [member for member in members if member["group_id"] == group["id"]],
             "current_restamp": _current(restamps.get(group["id"], []))}
            for group in groups]


def ledger(conn, code):
    """Audit view: original readings (with their individual restamps), every
    group (active or withdrawn), every group restamp including voided ones,
    and every recorded withdrawal."""
    runs.find(conn, code)
    readings = conn.execute(
        "SELECT p.*,c.double_probability,c.disposition,w.physical_count,w.verifier_id,w.verified_at "
        "FROM feeder_passages p "
        "LEFT JOIN passage_classifications c USING(run_code,feed_index) "
        "LEFT JOIN restamp_checks w USING(run_code,feed_index) "
        "WHERE p.run_code=%s ORDER BY p.feed_index", (code,),
    ).fetchall()
    stubs = {}
    for row in conn.execute(
        "SELECT feed_index,stub_serial FROM witnessed_stubs WHERE run_code=%s "
        "ORDER BY feed_index,stub_serial", (code,),
    ).fetchall():
        stubs.setdefault(row["feed_index"], []).append(row["stub_serial"])
    readings = [{**reading, "witnessed_serials": stubs.get(reading["feed_index"], [])}
                for reading in readings]
    groups_log = conn.execute(
        "SELECT * FROM reading_groups WHERE run_code=%s ORDER BY id", (code,),
    ).fetchall()
    members = conn.execute(
        "SELECT m.*,p.leading_serial,c.disposition FROM reading_group_members m "
        "JOIN feeder_passages p ON p.run_code=m.run_code AND p.feed_index=m.feed_index "
        "LEFT JOIN passage_classifications c ON c.run_code=p.run_code AND c.feed_index=p.feed_index "
        "WHERE m.run_code=%s ORDER BY m.group_id,m.feed_index", (code,),
    ).fetchall()
    restamps = _restamp_views(conn, [group["id"] for group in groups_log])
    withdrawals = conn.execute(
        "SELECT * FROM reading_group_withdrawals WHERE run_code=%s ORDER BY id", (code,),
    ).fetchall()
    return {
        "run_code": code,
        "readings": readings,
        "groups": [{"group": group,
                    "active": group["withdrawn_at"] is None,
                    "members": [member for member in members if member["group_id"] == group["id"]],
                    "restamps": restamps.get(group["id"], []),
                    "current_restamp": _current(restamps.get(group["id"], []))}
                   for group in groups_log],
        "withdrawals": withdrawals,
    }
