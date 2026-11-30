"""跨模块业务逻辑测试：覆盖工坊-谱系-学徒-考核-评级-作品-展览-经费-培训链路。"""
from __future__ import annotations

import json
import pytest
import sqlite3
import tempfile
from fastapi.testclient import TestClient

from app.main import app
from app.store import store
from app.seed import SEED_ROWS

client = TestClient(app)


@pytest.fixture(autouse=True)
def setup_db(monkeypatch):
    """每个测试前使用临时目录重置数据库。"""
    tmpdir = tempfile.mkdtemp()
    db_path = f"{tmpdir}/test_workbench.sqlite3"
    monkeypatch.setenv("WORKBENCH_DB", db_path)

    # 创建测试数据库
    from pathlib import Path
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


# ==================== 1. 工坊创建→谱系自动生成 ====================

def test_workshop_create_generates_lineage_root():
    """T1: 创建工坊后自动生成谱系根节点"""
    resp = client.post("/api/workshop", json={
        "values": {"工坊名称": "测试工坊", "所属流派": "测试流派", "创办年份": "2024",
                    "传承人": "张传承", "负责人": "李负责", "登记编号": "WORK-TEST"}
    })
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    workshop_id = data["entry"]["id"]

    lineage = [r for r in store.rows("lineage") if r.get("workshop_id") == workshop_id]
    assert len(lineage) == 1
    assert lineage[0]["root_node"] is True
    assert lineage[0]["掌门人"] == "张传承"


def test_workshop_withdraw_cascades_to_lineage():
    """T2: 撤回工坊联动撤回谱系根节点"""
    w = store.find("workshop", 1)
    assert w["status"] == "已确认"

    resp = client.post("/api/workshop/1/actions", json={"action": "撤回记录"})
    assert resp.status_code == 200
    assert resp.json()["ok"] is True

    lineage_nodes = store.cross_ref("lineage", "workshop_id", 1)
    assert len(lineage_nodes) > 0
    for node in lineage_nodes:
        assert node["status"] == "已撤回"


# ==================== 2. 谱系→学徒跨模块校验 ====================

def test_apprentice_requires_confirmed_lineage():
    """T3: 学徒登记时谱系必须已确认"""
    resp = client.post("/api/apprentice", json={
        "values": {"学员姓名": "新学员", "入门时间": "2025-01-01",
                    "所学技艺": "测试技艺", "lineage_id": 5, "technique_id": 1}
    })
    assert resp.status_code == 200
    assert resp.json()["ok"] is False
    assert "尚未确认" in resp.json()["message"]


def test_apprentice_requires_confirmed_technique():
    """T4: 学徒登记时技艺必须已确认"""
    resp = client.post("/api/apprentice", json={
        "values": {"学员姓名": "新学员", "入门时间": "2025-01-01",
                    "所学技艺": "闽漆髹涂", "lineage_id": 4, "technique_id": 5}
    })
    assert resp.status_code == 200
    assert resp.json()["ok"] is False
    assert "尚未确认" in resp.json()["message"]


def test_lineage_withdraw_blocked_by_confirmed_apprentice():
    """T5: 谱系撤回时若有已确认学徒则阻止"""
    resp = client.post("/api/lineage/4/actions", json={"action": "撤回记录"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is False
    assert "已确认学徒" in data["message"]


# ==================== 3. 技艺→作品跨模块校验 ====================

def test_artifact_requires_confirmed_technique():
    """T6: 作品收录时要求技艺已确认"""
    resp = client.post("/api/artifact", json={
        "values": {"作品名称": "测试作品", "创作年份": "2025",
                    "所用技法": "闽漆髹涂", "technique_id": 5}
    })
    assert resp.status_code == 200
    assert resp.json()["ok"] is False
    assert "尚未确认" in resp.json()["message"]


def test_technique_withdraw_blocked_by_confirmed_artifact():
    """T7: 技艺撤回时若有已确认作品则阻止"""
    resp = client.post("/api/technique/1/actions", json={"action": "撤回记录"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is False
    assert "已确认作品" in data["message"]


# ==================== 4. 作品→展览跨模块校验 ====================

def test_exhibition_confirm_requires_artifact_confirmed():
    """T8: 确认展览前参展作品须已确认"""
    resp = client.post("/api/exhibition/4/actions", json={"action": "确认展览"})
    assert resp.status_code == 200
    assert resp.json()["ok"] is False
    assert "须先确认作品" in resp.json()["message"]


def test_exhibition_confirm_with_confirmed_artifact():
    """T9: 确认展览时参展作品已确认则成功"""
    resp = client.post("/api/exhibition/1/actions", json={"action": "确认展览"})
    assert resp.status_code == 200
    assert resp.json()["ok"] is True


# ==================== 5. 学徒→考核→评级三联动 ====================

def test_assessment_requires_confirmed_apprentice():
    """T10: 考核创建时参评学员必须已确认"""
    resp = client.post("/api/assessment", json={
        "values": {"考核项目": "测试考核", "参评学员": "林小漆",
                    "评分结果": "待评定", "apprentice_id": 5}
    })
    assert resp.status_code == 200
    assert resp.json()["ok"] is False
    assert "须先确认学徒" in resp.json()["message"]


def test_review_submit_requires_passed_assessment():
    """T11: 评级申报时学徒须有已通过考核"""
    resp0 = client.post("/api/apprentice/4/actions", json={"action": "登记学徒"})
    assert resp0.status_code == 200
    assert resp0.json()["ok"] is True

    resp = client.post("/api/review/5/actions", json={"action": "提交申报"})
    assert resp.status_code == 200
    assert resp.json()["ok"] is False
    assert "没有已通过的考核记录" in resp.json()["message"]


def test_review_submit_with_passed_assessment():
    """T12: 评级申报关联已通过考核则成功"""
    resp = client.post("/api/review/1/actions", json={"action": "提交申报"})
    assert resp.status_code == 200
    assert resp.json()["ok"] is True


# ==================== 6. 经费→培训跨模块校验 ====================

def test_training_requires_funding_verified():
    """T13: 开课登记前经费须已核销"""
    with store.edit("training"):
        training = store.find("training", 4)
        training["funding_id"] = 4
    resp = client.post("/api/training/4/actions", json={"action": "开课登记"})
    assert resp.status_code == 200
    assert resp.json()["ok"] is False
    assert "须先核销经费" in resp.json()["message"]


def test_training_with_verified_funding():
    """T14: 经费已核销时开课登记成功"""
    resp = client.post("/api/training/1/actions", json={"action": "开课登记"})
    assert resp.status_code == 200
    assert resp.json()["ok"] is True


# ==================== 7. 学徒撤回联动考核和评级 ====================

def test_apprentice_withdraw_cascades_assessment_and_review():
    """T15: 撤回学徒联动撤回考核和评级"""
    resp = client.post("/api/apprentice/1/actions", json={"action": "撤回记录"})
    assert resp.status_code == 200
    assert resp.json()["ok"] is True

    assessment = store.find("assessment", 1)
    assert assessment["status"] == "已撤回"

    review = store.find("review", 1)
    assert review["status"] == "已撤回"


# ==================== 8. 整体级联和数据一致性 ====================

def test_funding_withdraw_cascades_training():
    """T16: 撤回经费联动撤回培训"""
    resp = client.post("/api/funding/1/actions", json={"action": "撤回记录"})
    assert resp.status_code == 200
    assert resp.json()["ok"] is True

    training = store.find("training", 1)
    assert training["status"] == "已撤回"


def test_artifact_withdraw_cascades_exhibition():
    """T17: 撤回作品联动撤回展览"""
    resp = client.post("/api/artifact/1/actions", json={"action": "撤回记录"})
    assert resp.status_code == 200
    assert resp.json()["ok"] is True

    exhibition = store.find("exhibition", 1)
    assert exhibition["status"] == "已撤回"


def test_cross_module_consistency_roundtrip():
    """T18: 跨模块确认→撤回→重新确认 循环"""
    resp1 = client.post("/api/artifact/2/actions", json={"action": "撤回记录"})
    assert resp1.status_code == 200
    assert resp1.json()["ok"] is True

    a = store.find("artifact", 2)
    assert a["status"] == "已撤回"

    resp2 = client.post("/api/artifact/2/actions", json={"action": "收录作品"})
    assert resp2.status_code == 200
    assert resp2.json()["ok"] is True

    a2 = store.find("artifact", 2)
    assert a2["status"] == "已确认"
    assert a2["artifact_status_verified"] is True


def test_health_check():
    """T19: 健康检查"""
    resp = client.get("/api/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    assert data["modules"] == 20


def test_overview_returns_correct_counts():
    """T20: 运营概览统计正确"""
    resp = client.get("/api/overview")
    assert resp.status_code == 200
    data = resp.json()
    assert "cards" in data
    assert "modules" in data
    assert len(data["modules"]) == 20


def test_cross_module_full_chain():
    """T21: 全链路跨模块：工坊→谱系→学徒→考核→评级"""
    r1 = client.post("/api/workshop", json={
        "values": {"工坊名称": "链路测试工坊", "所属流派": "测试流派",
                    "创办年份": "2025", "传承人": "王大师"}
    })
    assert r1.status_code == 200
    w = r1.json()["entry"]
    workshop_id = w["id"]

    lineage_list = store.cross_ref("lineage", "workshop_id", workshop_id)
    assert len(lineage_list) == 1

    r2 = client.post(f"/api/lineage/{lineage_list[0]['id']}/actions", json={"action": "认证谱系"})
    assert r2.status_code == 200
    assert r2.json()["ok"] is True

    r3 = client.post("/api/technique/1/actions", json={"action": "登记技艺"})
    assert r3.status_code == 200
    assert r3.json()["ok"] is True

    r4 = client.post("/api/apprentice", json={
        "values": {"学员姓名": "链路学徒", "入门时间": "2025-06-01",
                    "所学技艺": "青花勾线", "指导师傅": "王大师",
                    "lineage_id": lineage_list[0]["id"], "technique_id": 1}
    })
    assert r4.status_code == 200
    assert r4.json()["ok"] is True
    apprentice_id = r4.json()["entry"]["id"]

    r5 = client.post(f"/api/apprentice/{apprentice_id}/actions", json={"action": "登记学徒"})
    assert r5.status_code == 200
    assert r5.json()["ok"] is True

    r6 = client.post("/api/assessment", json={
        "values": {"考核项目": "综合考核", "参评学员": "链路学徒",
                    "评分结果": "优秀(90分)", "apprentice_id": apprentice_id}
    })
    assert r6.status_code == 200
    assert r6.json()["ok"] is True
    assessment_id = r6.json()["entry"]["id"]

    with store.edit("assessment"):
        assess = store.find("assessment", assessment_id)
        assess["result"] = "pass"

    r7 = client.post(f"/api/assessment/{assessment_id}/actions", json={"action": "确认考评"})
    assert r7.status_code == 200
    assert r7.json()["ok"] is True

    r8 = client.post("/api/review", json={
        "values": {"申报级别": "省级非遗传承人", "技艺类别": "青花",
                    "推荐单位": "测试单位", "apprentice_id": apprentice_id}
    })
    assert r8.status_code == 200
    review_entry = r8.json()["entry"]

    r9 = client.post(f"/api/review/{review_entry['id']}/actions", json={"action": "提交申报"})
    assert r9.status_code == 200
    assert r9.json()["ok"] is True