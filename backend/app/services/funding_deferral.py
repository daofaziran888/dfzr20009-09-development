"""拨款延期登记领域服务。

到账延迟时由财务登记延期批次，把关联经费置为冻结状态：
- 冻结只挡住新的开班与用款申请，已发生款项不退回经费余额；
- 恢复凭据按批次闭环，前一次恢复不能让本次冻结失效；
- 恢复后培训沿用原课程身份、原用途与原经费来源，走原审批继续办理。
"""
from __future__ import annotations

from datetime import date
from typing import Any

from app.services.base import BaseModuleService
from app.store import store


class FundingDeferralService(BaseModuleService):
    MODULE = "funding_deferral"
    ENTITY = "拨款延期登记"
    OPERATION_TERM = "登记延期"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "登记编号", "批次号", "延期原因", "登记日期", "恢复日期",
        "负责人", "关联经费", "关联课程", "生效版本", "备注说明",
    ]
    REQUIRED_FIELDS = ["延期原因", "批次号", "登记日期", "funding_id"]
    STATUS_ORDER = ["草稿", "待确认", "已冻结", "已恢复"]
    ACTION_RULES = {
        "登记延期": "已冻结",
        "恢复使用": "已恢复",
        "提交确认": "待确认",
    }
    NEGATIVE_ACTIONS: list[str] = []

    def list_entries(self, **kwargs: Any) -> tuple[list[dict[str, Any]], int]:
        items, total = super().list_entries(**kwargs)
        for item in items:
            self._decorate(item)
        return items, total

    def get_entry(self, entry_id: int) -> dict[str, Any] | None:
        entry = super().get_entry(entry_id)
        if entry is not None:
            self._decorate(entry)
        return entry

    @staticmethod
    def _decorate(entry: dict[str, Any]) -> None:
        funding = store.find("funding", entry.get("funding_id"))
        training = store.find("training", entry.get("training_id"))
        entry["关联经费"] = funding.get("拨款来源") if funding else None
        entry["关联课程"] = training.get("课程名称") if training else None

    # ------------------------------------------------------------------ 创建
    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        with store.edit(self.MODULE):
            entry, missing = self._create_entry(values)
            if entry is None:
                return None, missing
            entry["登记编号"] = entry.get("登记编号") or f"DEFER-{entry['id']:04d}"
            entry["funding_id"] = values.get("funding_id")
            entry["training_id"] = values.get("training_id")
            entry["恢复日期"] = None
        return entry, []

    # ------------------------------------------------------------------ 动作
    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        # 本模块凭据状态在自身事务内完成校验与写入。
        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, entry_id)
            if entry is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            target = self.ACTION_RULES.get(action)
            if target is None:
                return None, f"动作「{action}」不属于{self.MODULE}可执行范围"

            funding_id = entry.get("funding_id")
            funding = store.find("funding", funding_id)
            if funding is None:
                return None, f"关联经费ID {funding_id} 不存在"

            if action == "登记延期":
                open_batch = next(
                    (row for row in store.rows(self.MODULE)
                     if row.get("funding_id") == funding_id
                     and row.get("status") == "已冻结"),
                    None,
                )
                if open_batch is not None:
                    return None, (
                        f"经费 {funding.get('拨款来源', '')} 已存在未恢复的延期批次"
                        f" {open_batch.get('批次号', '')}，须先恢复再登记新批次"
                    )
                entry["status"] = "已冻结"
                entry["pending"] = False
                entry["abnormal"] = False
                freeze_batch = entry.get("批次号")
            elif action == "恢复使用":
                # 批次边界优先校验：经费当前冻结批次与凭据批次不一致时，
                # 说明这是一张旧恢复凭据，不能让本次新冻结失效。
                if funding.get("frozen") and funding.get("frozen_batch") != entry.get("批次号"):
                    return None, (
                        f"经费当前冻结批次为 {funding.get('frozen_batch')}，"
                        f"与凭据批次 {entry.get('批次号', '')} 不一致，本次恢复不能解除新冻结"
                    )
                if entry.get("status") != "已冻结":
                    return None, (
                        f"延期批次 {entry.get('批次号', '')} 当前状态为 {entry.get('status', '')}，"
                        "仅冻结中的批次可恢复使用"
                    )
                entry["status"] = "已恢复"
                entry["pending"] = False
                entry["abnormal"] = False
                entry["恢复日期"] = entry.get("恢复日期") or date.today().isoformat()
                recover_batch = entry.get("批次号")
            else:
                entry["status"] = target
                entry["pending"] = target not in ("已冻结", "已恢复")
                return entry, f"{self.ENTITY}已{action}"

        # 跨模块联动使用独立事务，确保经费/培训的改动被持久化。
        if action == "登记延期":
            with store.edit("funding"):
                f = store.find("funding", funding_id)
                # 已发生款项不退回余额：只置冻结标记，不动 used/balance。
                f["frozen"] = True
                f["frozen_batch"] = freeze_batch
            with store.edit("training"):
                self._sync_training_on_freeze(entry, funding_id)
            return entry, f"{self.ENTITY}已{action}，经费批次 {freeze_batch} 已冻结"

        if action == "恢复使用":
            with store.edit("funding"):
                f = store.find("funding", funding_id)
                # 二次核对批次边界，避免并发下旧凭据解除新冻结。
                if f.get("frozen_batch") != recover_batch:
                    return None, (
                        f"经费当前冻结批次为 {f.get('frozen_batch')}，"
                        f"与凭据批次 {recover_batch} 不一致，本次恢复不能解除新冻结"
                    )
                f["frozen"] = False
                f["frozen_batch"] = None
            with store.edit("training"):
                self._sync_training_on_recover(entry, funding_id)
            return entry, (
                f"经费批次 {recover_batch} 已恢复，"
                "沿用原课程身份与原用途，可走原审批继续办理"
            )

        return entry, f"{self.ENTITY}已{action}"

    # ------------------------------------------------------------- 培训联动
    def _sync_training_on_freeze(self, entry: dict[str, Any], funding_id: Any) -> None:
        training_id = entry.get("training_id")
        trainings = (
            [store.find("training", training_id)] if training_id
            else store.cross_ref("training", "funding_id", funding_id)
        )
        for tr in trainings:
            if tr is None:
                continue
            # 未开课培训进入待恢复；已确认开课的不动，已核销旧支出也不受影响。
            if tr.get("status") in ("草稿", "待确认"):
                tr["status"] = "待恢复"
                tr["pending"] = True
                tr["abnormal"] = False
                tr["deferral_id"] = entry["id"]

    def _sync_training_on_recover(self, entry: dict[str, Any], funding_id: Any) -> None:
        training_id = entry.get("training_id")
        trainings = (
            [store.find("training", training_id)] if training_id
            else store.cross_ref("training", "deferral_id", entry["id"])
        )
        for tr in trainings:
            if tr is None:
                continue
            if tr.get("status") == "待恢复":
                # 恢复后回到原审批节点（待确认），课程身份、原用途、原经费来源保持不变。
                tr["status"] = "待确认"
                tr["pending"] = True
                tr["abnormal"] = False
                tr["funding_id"] = tr.get("original_funding_id") or funding_id

    def domain_snapshot(self) -> dict[str, Any]:
        base = super().domain_snapshot()
        rows = store.rows(self.MODULE)
        base["frozen"] = sum(1 for r in rows if r.get("status") == "已冻结")
        base["recovered"] = sum(1 for r in rows if r.get("status") == "已恢复")
        return base
