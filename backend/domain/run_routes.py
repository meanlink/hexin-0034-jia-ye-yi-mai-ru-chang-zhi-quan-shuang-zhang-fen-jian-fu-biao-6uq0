from fastapi import APIRouter, Depends, Path

from core.access import allow
from core.db import transaction
from domain import groups, passages, reconciliation, runs, sorting, witnesses
from domain.contracts import Code, ReadingGroupConfirmation, ReadingGroupWithdrawal, RunEntry, ScanReading, Witness

router = APIRouter(prefix="/feeder-runs", tags=["Intake and restamping"])


@router.post("", status_code=201)
def new_run(body: RunEntry, user=Depends(allow("operator", "admin"))):
    with transaction() as conn:
        return runs.create(conn, body, user["id"])


@router.get("/{code}")
def run_detail(code: Code, _user=Depends(allow())):
    with transaction() as conn:
        return runs.find(conn, code)


@router.get("/{code}/passages")
def read_passages(code: Code, _user=Depends(allow())):
    with transaction() as conn:
        runs.find(conn, code)
        return {"passages": passages.entries_with_scores(conn, code)}


@router.post("/{code}/passages", status_code=201)
def add_passage(code: Code, body: ScanReading, user=Depends(allow("operator", "admin"))):
    with transaction() as conn:
        return passages.add(conn, code, body, user["id"])


@router.post("/{code}/sort", status_code=202)
def sort(code: Code, user=Depends(allow("operator", "admin"))):
    with transaction() as conn:
        return sorting.request(conn, code, user["id"])


@router.put("/{code}/passages/{feed_index}/restamp")
def restamp(code: Code, body: Witness, feed_index: int = Path(ge=1, le=200), user=Depends(allow("admin"))):
    with transaction() as conn:
        return witnesses.record(conn, code, feed_index, body.stub_serials, user["id"])


@router.get("/{code}/balance")
def view_balance(code: Code, _user=Depends(allow())):
    with transaction() as conn:
        return reconciliation.balance(conn, runs.find(conn, code))


@router.get("/{code}/ledger")
def view_ledger(code: Code, _user=Depends(allow())):
    with transaction() as conn:
        return groups.ledger(conn, code)


@router.post("/{code}/reading-groups", status_code=201)
def confirm_group(code: Code, body: ReadingGroupConfirmation, user=Depends(allow("admin"))):
    with transaction() as conn:
        return groups.confirm(conn, code, body.feed_indices, user["id"])


@router.get("/{code}/reading-groups/{group_id}")
def group_detail(code: Code, group_id: int = Path(ge=1), _user=Depends(allow())):
    with transaction() as conn:
        return groups.detail(conn, code, group_id)


@router.put("/{code}/reading-groups/{group_id}/restamp")
def restamp_group(code: Code, body: Witness, group_id: int = Path(ge=1), user=Depends(allow("admin"))):
    with transaction() as conn:
        return groups.restamp(conn, code, group_id, body.stub_serials, user["id"])


@router.post("/{code}/reading-groups/{group_id}/withdraw")
def withdraw_group(code: Code, body: ReadingGroupWithdrawal, group_id: int = Path(ge=1),
                   user=Depends(allow("admin"))):
    with transaction() as conn:
        return groups.withdraw(conn, code, group_id, body.request_key, user["id"])


@router.post("/{code}/release")
def release(code: Code, user=Depends(allow("admin"))):
    with transaction() as conn:
        return reconciliation.release(conn, code, user["id"])
