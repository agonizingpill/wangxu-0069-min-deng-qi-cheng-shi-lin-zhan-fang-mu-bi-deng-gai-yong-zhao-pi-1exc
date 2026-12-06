"""End-to-end HTTP + PostgreSQL tests for the tour exposure subsystem.

Skips automatically when no PostgreSQL is reachable (see conftest).  The test
boots the real FastAPI app (migrations + demo accounts via lifespan) and drives
the same lifecycle the operations runbook describes.
"""
import os
import uuid

import pytest

os.environ["SEED_DEMO"] = "true"  # ensure demo accounts + seed data exist

pytestmark = pytest.mark.usefixtures("db_ready")

DAY_PAYLOAD = {
    "label": "API 集成测试讲解日",
    "exposure_quota": 8550,
    "visibility_threshold": 0.40,
    "popular_booked": 20,
    "small_booked": 8,
    "tiers": [
        {"code": "T1", "label": "一档微光", "flux_lm": 120, "lux_cap": 30,
         "visibility_p10": 0.52, "visibility_p50": 0.66, "visibility_p90": 0.78, "ordinal": 1},
        {"code": "T2", "label": "二档基础", "flux_lm": 260, "lux_cap": 60,
         "visibility_p10": 0.61, "ordinal": 2},
        {"code": "T3", "label": "三档清晰", "flux_lm": 480, "lux_cap": 100,
         "visibility_p10": 0.70, "ordinal": 3},
        {"code": "T4", "label": "四档高清", "flux_lm": 720, "lux_cap": 150,
         "visibility_p10": 0.76, "ordinal": 4},
        {"code": "T5", "label": "深罩不过线", "flux_lm": 900, "lux_cap": 200,
         "visibility_p10": 0.28, "ordinal": 5},
    ],
    "sessions": [
        {"code": "TOUR-01", "title": "晨场小团", "start_at": "08:30", "duration_min": 40, "booked_count": 5},
        {"code": "TOUR-02", "title": "热门精讲", "start_at": "09:15", "duration_min": 60, "booked_count": 34},
        {"code": "TOUR-03", "title": "常规场", "start_at": "10:30", "duration_min": 45, "booked_count": 14},
        {"code": "TOUR-04", "title": "午间热门", "start_at": "11:30", "duration_min": 40, "booked_count": 22},
        {"code": "TOUR-05", "title": "闭馆小场", "start_at": "14:00", "duration_min": 50, "booked_count": 6},
    ],
}


@pytest.fixture(scope="module")
def client():
    from fastapi.testclient import TestClient
    from main import app
    with TestClient(app) as test_client:
        yield test_client


def _login(client, username, password):
    response = client.post("/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text
    return response.json()["access_token"]


@pytest.fixture(scope="module")
def admin_headers(client):
    token = _login(client, "admin", "admin-wangxu-demo")
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(scope="module")
def viewer_headers(client):
    token = _login(client, "viewer", "viewer-wangxu-demo")
    return {"Authorization": f"Bearer {token}"}


def _create_day(client, headers, code=None, payload=None):
    code = code or f"API-{uuid.uuid4().hex[:12].upper()}"
    body = {**(payload or DAY_PAYLOAD), "code": code}
    response = client.post("/tour-days", json=body, headers=headers)
    assert response.status_code == 201, response.text
    return code, response.json()


def test_openapi_lists_tour_endpoints(client):
    paths = client.get("/openapi.json").json()["paths"]
    for path in ("/tour-days", "/tour-days/{code}",
                 "/tour-days/{code}/sessions/{session_code}/lock",
                 "/tour-days/{code}/sessions/{session_code}/measurement",
                 "/tour-days/{code}/replan"):
        assert path in paths, path


def test_authentication_and_role_enforcement(client, admin_headers, viewer_headers):
    code, _ = _create_day(client, admin_headers)
    assert client.get(f"/tour-days/{code}").status_code == 401
    ok = client.get(f"/tour-days/{code}", headers=viewer_headers)
    assert ok.status_code == 200
    # viewer may read but may not lock / settle / replan.
    denied = client.post(f"/tour-days/{code}/sessions/TOUR-01/lock", headers=viewer_headers)
    assert denied.status_code == 403
    denied_replan = client.post(f"/tour-days/{code}/replan", headers=viewer_headers)
    assert denied_replan.status_code == 403


def test_seeded_demo_day_is_present_and_planned(client, admin_headers):
    response = client.get("/tour-days/PAPER-DAY-01", headers=admin_headers)
    assert response.status_code == 200, response.text
    day = response.json()
    assert day["quota"] == 8550
    by_code = {s["code"]: s for s in day["sessions"]}
    assert by_code["TOUR-04"]["tier_code"] == "PAPER-T2"
    assert by_code["TOUR-02"]["tier_code"] == "PAPER-T1"
    # The P10-failing tier exists in the catalogue but never enters a menu.
    assert {t["code"] for t in day["tiers"]} == {
        "PAPER-T1", "PAPER-T2", "PAPER-T3", "PAPER-T4", "PAPER-T5"}
    for session in day["sessions"]:
        detail = session["plan_detail"]
        assert "PAPER-T5" not in detail.get("menu", [])


def test_full_lifecycle_lock_refund_idempotent_replan(client, admin_headers):
    code, created = _create_day(client, admin_headers)
    assert created["accounting"]["held_reserved"] == 8250
    by_code = {s["code"]: s for s in created["sessions"]}
    assert by_code["TOUR-01"]["tier_code"] == "T1"
    assert by_code["TOUR-04"]["tier_code"] == "T2"

    # Opening locks the early small session to its planned T1 reservation.
    lock = client.post(f"/tour-days/{code}/sessions/TOUR-01/lock", headers=admin_headers)
    assert lock.status_code == 200, lock.text
    assert lock.json()["lock"]["reserved_exposure"] == 1200

    # Locking twice is a conflict and never changes the frozen tier.
    relock = client.post(f"/tour-days/{code}/sessions/TOUR-01/lock", headers=admin_headers)
    assert relock.status_code == 409

    # Measurement callback carries an idempotency key header; measured 720 vs
    # reserved 1200 -> 480 refund.
    headers = {**admin_headers, "Idempotency-Key": f"CB-{uuid.uuid4().hex}"}
    report = client.post(
        f"/tour-days/{code}/sessions/TOUR-01/measurement",
        json={"session_code": "TOUR-01", "measured_exposure": 720}, headers=headers)
    assert report.status_code == 200, report.text
    body = report.json()
    assert body["duplicate"] is False
    assert body["settlement"]["refund_exposure"] == 480
    assert body["settlement"]["reserved_exposure"] == 1200

    # Retried callback with the same key (and even a different payload) must
    # return the original settlement and not refund again.
    retry = client.post(
        f"/tour-days/{code}/sessions/TOUR-01/measurement",
        json={"session_code": "TOUR-01", "measured_exposure": 9999}, headers=headers)
    assert retry.status_code == 200
    retry_body = retry.json()
    assert retry_body["duplicate"] is True
    assert retry_body["settlement"]["refund_exposure"] == 480

    view = client.get(f"/tour-days/{code}", headers=admin_headers).json()
    assert view["accounting"]["refunded_exposure"] == 480
    assert len(view["settlements"]) == 1
    settled = next(s for s in view["sessions"] if s["code"] == "TOUR-01")
    assert settled["status"] == "settled"
    assert settled["measured_exposure"] == 720

    # Posting the refund already redistributes the freed quota: the embedded
    # replan upgrades the hottest unstarted session TOUR-02 T1 -> T2.
    auto_changes = {c["session_code"]: c for c in report.json()["replan"]["changes"]}
    assert auto_changes["TOUR-02"]["from_tier"] == "T1"
    assert auto_changes["TOUR-02"]["to_tier"] == "T2"

    # An explicit replan endpoint stays available and is idempotent once the
    # lineup already reflects the new quota (no duplicate changes).
    replan = client.post(f"/tour-days/{code}/reschedule", headers=admin_headers)
    assert replan.status_code == 200, replan.text
    assert replan.json()["replan"]["changes"] == []
    view2 = client.get(f"/tour-days/{code}", headers=admin_headers).json()
    by_code2 = {s["code"]: s for s in view2["sessions"]}
    assert by_code2["TOUR-02"]["tier_code"] == "T2"
    # Accounting identity holds after the replan.
    acc = view2["accounting"]
    assert abs(acc["quota"] - acc["held_reserved"] - acc["consumed_exposure"]
               - acc["free_balance"]) < 1e-6

    # Late callback for the now-locked TOUR-02 (locked at its new T2 plan? It
    # was replanned to T2 but not locked yet). Lock it first, then report via
    # the /report alias with a body-level report ref.
    lock2 = client.post(f"/tour-days/{code}/sessions/TOUR-02/lock", headers=admin_headers)
    assert lock2.status_code == 200
    assert lock2.json()["lock"]["tier_code"] == "T2"
    late = client.post(
        f"/tour-days/{code}/sessions/TOUR-02/report",
        json={"report_ref": f"LATE-{uuid.uuid4().hex}", "measured_exposure": 2100},
        headers=admin_headers)
    assert late.status_code == 200, late.text
    assert late.json()["settlement"]["session_code"] == "TOUR-02"
    assert late.json()["settlement"]["refund_exposure"] == 1500  # 3600 - 2100


def test_gate_failure_and_off_day_over_http(client, admin_headers):
    payload = {
        "exposure_quota": 10000,
        "tiers": [{"code": "DARK", "lux_cap": 120, "flux_lm": 900, "visibility_p10": 0.18}],
        "sessions": [{"code": "D1", "duration_min": 30, "booked_count": 4}],
    }
    code, day = _create_day(client, admin_headers, payload=payload)
    session = day["sessions"][0]
    assert session["lights_off"] is True and session["tier_code"] is None
    assert session["plan_reason"] == "off_no_usable_tier"
    # Locking the dark session and settling zero exposure is allowed.
    assert client.post(f"/tour-days/{code}/sessions/D1/lock", headers=admin_headers).status_code == 200
    report = client.post(
        f"/tour-days/{code}/sessions/D1/callback",
        json={"report_ref": f"OFF-{uuid.uuid4().hex}", "measured_exposure": 0},
        headers=admin_headers)
    assert report.status_code == 200
    assert report.json()["settlement"]["refund_exposure"] == 0


def test_duplicate_day_code_conflicts(client, admin_headers):
    code, _ = _create_day(client, admin_headers)
    again = client.post("/tour-days", json={**DAY_PAYLOAD, "code": code}, headers=admin_headers)
    assert again.status_code == 409
