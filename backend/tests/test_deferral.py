"""拨款延期登记与培训领料恢复场景测试。

覆盖：延期冻结/恢复凭据批次边界、冻结不退回已发生款项、
300 元已受理申领可发料而 200 元未受理申领须等恢复、
恢复后沿用原课程身份与原用途走原审批、400 元旧支出可回查旧来源。
"""
from __future__ import annotations

import json
import sqlite3
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.store import store
from app.seed import SEED_ROWS

client = TestClient(app)

FUNDING_ID = 6
TRAINING_ID = 6
REQ_ACCEPTED = 1   # 300 元，冻结前已受理
REQ_PENDING = 2    # 200 元，冻结后未受理
REQ_OLD = 3        # 400 元，已核销旧付款


@pytest.fixture(autouse=True)
def setup_db(monkeypatch):
    tmpdir = tempfile.mkdtemp()
    db_path = f"{tmpdir}/test_deferral.sqlite3"
    monkeypatch.setenv("WORKBENCH_DB", db_path)
    p = Path(db_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(str(p))
    db.execute("CREATE TABLE IF NOT EXISTS modules (name TEXT PRIMARY KEY, records TEXT NOT NULL)")
    db.executemany(
        "INSERT OR IGNORE INTO modules VALUES (?,?)",
        [(name, json.dumps(rows, ensure_ascii=False)) for name, rows in SEED_ROWS.items()],
    )
    db.commit()
    db.close()
    store.path = p
    store.active.set(None)
    store.__init__()
    yield


def _register_deferral(batch: str = "BATCH-2025-02") -> int:
    resp = client.post("/api/funding_deferral", json={
        "values": {
            "延期原因": "拨款到账延迟", "批次号": batch,
            "登记日期": "2025-10-25", "funding_id": FUNDING_ID, "training_id": TRAINING_ID,
        }
    })
    assert resp.status_code == 200
    assert resp.json()["ok"] is True
    return resp.json()["entry"]["id"]


# ==================== 1. 延期登记冻结经费与未开课培训 ====================

def test_deferral_freezes_funding_and_unopened_training():
    """登记延期后经费冻结，未开课培训进入待恢复，列表显示冻结状态。"""
    did = _register_deferral()
    resp = client.post(f"/api/funding_deferral/{did}/actions", json={"action": "登记延期"})
    assert resp.status_code == 200
    assert resp.json()["ok"] is True

    funding = store.find("funding", FUNDING_ID)
    assert funding["frozen"] is True
    assert funding["frozen_batch"] == "BATCH-2025-02"

    training = store.find("training", TRAINING_ID)
    assert training["status"] == "待恢复"
    assert training["deferral_id"] == did

    # 经费列表延期状态展示冻结批次
    listed = client.get("/api/funding").json()["items"]
    row = next(r for r in listed if r["id"] == FUNDING_ID)
    assert "冻结中" in row["延期状态"]


def test_freeze_does_not_refund_incurred_payments():
    """延期冻结不把已发生的 400 元款项退回余额。"""
    before = store.find("funding", FUNDING_ID)
    used_before, balance_before = before["used_amount"], before["balance_amount"]
    assert used_before == 400.0
    assert balance_before == 600.0

    did = _register_deferral()
    client.post(f"/api/funding_deferral/{did}/actions", json={"action": "登记延期"})

    after = store.find("funding", FUNDING_ID)
    assert after["used_amount"] == used_before
    assert after["balance_amount"] == balance_before


def test_freeze_blocks_new_training_open_class():
    """冻结期间开课登记被挡住，须先恢复。"""
    did = _register_deferral()
    client.post(f"/api/funding_deferral/{did}/actions", json={"action": "登记延期"})

    resp = client.post(f"/api/training/{TRAINING_ID}/actions", json={"action": "开课登记"})
    assert resp.json()["ok"] is False
    assert "延期冻结" in resp.json()["message"]


def test_freeze_blocks_new_funding_actions():
    """冻结期间经费核销/提交确认等用款类操作被暂停。"""
    did = _register_deferral()
    client.post(f"/api/funding_deferral/{did}/actions", json={"action": "登记延期"})
    resp = client.post(f"/api/funding/{FUNDING_ID}/actions", json={"action": "提交确认"})
    assert resp.json()["ok"] is False
    assert "延期冻结" in resp.json()["message"]


# ==================== 2. 培训领料：300 可交付 / 200 等恢复 ====================

def test_accepted_request_can_deliver_while_frozen():
    """冻结前已受理的 300 元申领，材料在库房，仍可确认发料。"""
    did = _register_deferral()
    client.post(f"/api/funding_deferral/{did}/actions", json={"action": "登记延期"})

    req = store.find("funding_request", REQ_ACCEPTED)
    assert req["accepted"] is True and req["delivered"] is False

    resp = client.post(f"/api/funding_request/{REQ_ACCEPTED}/actions", json={"action": "办理领料"})
    assert resp.json()["ok"] is True
    assert "照常交付" in resp.json()["message"]

    updated = store.find("funding_request", REQ_ACCEPTED)
    assert updated["delivered"] is True
    # 发料扣减可用余额（300：600 -> 300）
    assert store.find("funding", FUNDING_ID)["balance_amount"] == 300.0


def test_unaccepted_request_blocked_while_frozen():
    """冻结后未受理的 200 元申领不能受理也不能发料，须等恢复。"""
    did = _register_deferral()
    client.post(f"/api/funding_deferral/{did}/actions", json={"action": "登记延期"})

    r_accept = client.post(f"/api/funding_request/{REQ_PENDING}/actions", json={"action": "受理申领"})
    assert r_accept.json()["ok"] is False
    assert "延期冻结" in r_accept.json()["message"]

    r_deliver = client.post(f"/api/funding_request/{REQ_PENDING}/actions", json={"action": "办理领料"})
    assert r_deliver.json()["ok"] is False
    assert "等恢复" in r_deliver.json()["message"]

    # 列表交付判断分别给出可交付/等恢复
    items = client.get("/api/funding_request").json()["items"]
    verdicts = {r["id"]: r["交付判断"] for r in items}
    assert "可交付" in verdicts[REQ_ACCEPTED]
    assert "等恢复" in verdicts[REQ_PENDING]


def test_new_request_creation_allowed_but_acceptance_blocked():
    """冻结期可登记新申领，但受理被挡住（不丢单据，恢复后走原审批）。"""
    did = _register_deferral()
    client.post(f"/api/funding_deferral/{did}/actions", json={"action": "登记延期"})

    created = client.post("/api/funding_request", json={
        "values": {"申领金额": 100.0, "申领用途": "临时补料",
                   "funding_id": FUNDING_ID, "training_id": TRAINING_ID}
    })
    assert created.json()["ok"] is True
    new_id = created.json()["entry"]["id"]
    resp = client.post(f"/api/funding_request/{new_id}/actions", json={"action": "受理申领"})
    assert resp.json()["ok"] is False
    assert "延期冻结" in resp.json()["message"]


# ==================== 3. 恢复凭据与批次边界 ====================

def test_recover_unfreezes_and_resumes_original_approval():
    """恢复后经费解冻、培训回到待确认，沿用原身份/用途/来源，可重新开课。"""
    did = _register_deferral()
    client.post(f"/api/funding_deferral/{did}/actions", json={"action": "登记延期"})

    resp = client.post(f"/api/funding_deferral/{did}/actions", json={"action": "恢复使用"})
    assert resp.json()["ok"] is True

    funding = store.find("funding", FUNDING_ID)
    assert funding["frozen"] is False
    assert funding["frozen_batch"] is None

    training = store.find("training", TRAINING_ID)
    assert training["status"] == "待确认"
    # 原课程身份与原用途、原经费来源保持不变
    assert training["登记编号"] == "TRAI-0006"
    assert training["funding_id"] == training["original_funding_id"] == FUNDING_ID
    assert training["purpose"] == "青花传承进阶培训材料费"

    # 走原审批继续办理：恢复后可正常开课
    open_resp = client.post(f"/api/training/{TRAINING_ID}/actions", json={"action": "开课登记"})
    assert open_resp.json()["ok"] is True


def test_pending_request_resumes_after_recovery():
    """恢复后 200 元申领可受理并发料，走原审批继续办理。"""
    did = _register_deferral()
    client.post(f"/api/funding_deferral/{did}/actions", json={"action": "登记延期"})
    client.post(f"/api/funding_deferral/{did}/actions", json={"action": "恢复使用"})

    r1 = client.post(f"/api/funding_request/{REQ_PENDING}/actions", json={"action": "受理申领"})
    assert r1.json()["ok"] is True
    r2 = client.post(f"/api/funding_request/{REQ_PENDING}/actions", json={"action": "办理领料"})
    assert r2.json()["ok"] is True
    assert store.find("funding_request", REQ_PENDING)["delivered"] is True


def test_cannot_recover_already_recovered_batch():
    """历史已恢复批次不能再次恢复。"""
    resp = client.post("/api/funding_deferral/1/actions", json={"action": "恢复使用"})
    assert resp.json()["ok"] is False
    assert "仅冻结中的批次可恢复" in resp.json()["message"]


def test_batch_boundary_previous_recovery_does_not_clear_new_freeze():
    """前一次恢复凭据不能让本次新冻结失效。"""
    # 第一次冻结并恢复
    d1 = _register_deferral("BATCH-2025-02")
    client.post(f"/api/funding_deferral/{d1}/actions", json={"action": "登记延期"})
    client.post(f"/api/funding_deferral/{d1}/actions", json={"action": "恢复使用"})
    assert store.find("funding", FUNDING_ID)["frozen"] is False

    # 第二次冻结（新批次）
    d2 = _register_deferral("BATCH-2025-03")
    client.post(f"/api/funding_deferral/{d2}/actions", json={"action": "登记延期"})
    assert store.find("funding", FUNDING_ID)["frozen"] is True

    # 用第一次的旧凭据恢复，必须被批次边界挡住
    resp = client.post(f"/api/funding_deferral/{d1}/actions", json={"action": "恢复使用"})
    assert resp.json()["ok"] is False
    assert "不一致" in resp.json()["message"]
    # 本次冻结仍然有效
    assert store.find("funding", FUNDING_ID)["frozen"] is True

    # 用当前批次凭据恢复才能解冻
    ok = client.post(f"/api/funding_deferral/{d2}/actions", json={"action": "恢复使用"})
    assert ok.json()["ok"] is True
    assert store.find("funding", FUNDING_ID)["frozen"] is False


def test_cannot_register_second_open_deferral():
    """存在未恢复冻结批次时不能重复登记延期。"""
    d1 = _register_deferral("BATCH-2025-02")
    client.post(f"/api/funding_deferral/{d1}/actions", json={"action": "登记延期"})
    d2 = _register_deferral("BATCH-2025-03")
    resp = client.post(f"/api/funding_deferral/{d2}/actions", json={"action": "登记延期"})
    assert resp.json()["ok"] is False
    assert "未恢复的延期批次" in resp.json()["message"]


# ==================== 4. 旧支出可回查旧来源 ====================

def test_old_written_off_payment_traces_source_funding():
    """400 元旧付款已核销，恢复前后都能追到旧来源经费。"""
    old = store.find("funding_request", REQ_OLD)
    assert old["delivered"] is True
    assert old["source_funding_id"] == FUNDING_ID

    did = _register_deferral()
    client.post(f"/api/funding_deferral/{did}/actions", json={"action": "登记延期"})
    client.post(f"/api/funding_deferral/{did}/actions", json={"action": "恢复使用"})

    # 恢复后旧支出记录及其来源不变，仍可回查
    old_after = store.find("funding_request", REQ_OLD)
    assert old_after["status"] == "已办理"
    assert store.find("funding", old_after["source_funding_id"]) is not None
    items = client.get("/api/funding_request").json()["items"]
    old_row = next(r for r in items if r["id"] == REQ_OLD)
    assert "旧支出可回查" in old_row["交付判断"]


def test_insufficient_balance_asks_for_alternative_funding():
    """余额不足时提示重新找可用拨款。"""
    with store.edit("funding"):
        f = store.find("funding", FUNDING_ID)
        f["balance_amount"] = 100.0  # 300 元申领将超余额
    resp = client.post(f"/api/funding_request/{REQ_ACCEPTED}/actions", json={"action": "办理领料"})
    assert resp.json()["ok"] is False
    assert "重新找可用拨款" in resp.json()["message"]
