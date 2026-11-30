"""传承经费领域服务：核销经费时校验拨款有效率，被培训课程引用。

经费可被拨款延期登记置为冻结：冻结挡住新的开班与用款申请，
但不把已发生款项退回余额；列表通过「延期状态」展示当前冻结/恢复情况。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store


class FundingService(BaseModuleService):
    MODULE = "funding"
    ENTITY = "经费记录"
    OPERATION_TERM = "核销经费"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "拨款来源", "金额", "用途说明", "审核日期", "登记编号", "负责人",
        "延期状态", "已用金额", "可用余额", "生效版本", "备注说明",
    ]
    REQUIRED_FIELDS = ["拨款来源", "金额", "用途说明"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"核销经费": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]
    # 这些展示字段由领域逻辑派生或内部维护，登记弹窗不作为手工录入项。
    READONLY_FIELDS = ["延期状态", "已用金额", "可用余额"]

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
        if entry.get("frozen"):
            entry["延期状态"] = f"冻结中（{entry.get('frozen_batch') or '未命名批次'}）"
        else:
            entry["延期状态"] = "正常"
        entry["已用金额"] = entry.get("used_amount", 0.0)
        entry["可用余额"] = entry.get("balance_amount", entry.get("金额", 0.0))

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        entry, missing = super()._create_entry(values)
        if entry is None:
            return None, missing
        amount = float(values.get("金额") or 0.0)
        entry["is_verified"] = False
        entry["frozen"] = False
        entry["frozen_batch"] = None
        entry["used_amount"] = 0.0
        entry["balance_amount"] = amount
        return entry, []

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        with store.edit(self.MODULE):
            return self._create_entry(values)

    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, entry_id)
            if entry is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            # 冻结期间不允许新的用款/核销类操作，须先凭恢复凭据恢复。
            if entry.get("frozen") and action in ("核销经费", "提交确认"):
                return None, (
                    f"经费 {entry.get('拨款来源', '')} 处于延期冻结"
                    f"（批次 {entry.get('frozen_batch')}），暂停{action}，须先恢复使用"
                )
            result = self._run_action(entry_id, action)
            if result[0] is None:
                return result
            # 核销经费时标记为已验证
            if action == "核销经费":
                entry["is_verified"] = True
        # 撤回经费时联动撤回关联培训（冻结经费不允许走到这里，避免误退回已发生款项）
        if action == "撤回记录":
            with store.edit("training"):
                trainings = store.cross_ref("training", "funding_id", entry_id)
                for tr in trainings:
                    if tr.get("status") == "已确认":
                        tr["status"] = "已撤回"
                        tr["pending"] = False
                        tr["abnormal"] = True
        return result

    def domain_snapshot(self) -> dict[str, Any]:
        base = super().domain_snapshot()
        rows = store.rows(self.MODULE)
        base["verified"] = sum(1 for r in rows if r.get("is_verified"))
        base["frozen"] = sum(1 for r in rows if r.get("frozen"))
        return base
