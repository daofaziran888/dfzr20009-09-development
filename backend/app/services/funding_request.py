"""经费申领（培训领料）领域服务。

到账延迟造成财务延期登记与老师发料冲突，领料时按经费冻结状态分流：
- 冻结前经费端已受理的申领，材料仍在库房，可继续确认发料；
- 冻结后尚未受理的申领不能受理/发料，须等恢复凭据后走原审批；
- 恢复后沿用原审批继续办理，已核销旧支出仍可追到旧来源。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store


class FundingRequestService(BaseModuleService):
    MODULE = "funding_request"
    ENTITY = "经费申领"
    OPERATION_TERM = "办理领料"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "登记编号", "申领金额", "申领用途", "申领日期", "培训课程",
        "领料人", "拨款来源", "交付判断", "生效版本", "备注说明",
    ]
    REQUIRED_FIELDS = ["申领金额", "申领用途", "funding_id"]
    STATUS_ORDER = ["草稿", "已受理", "已办理"]
    ACTION_RULES = {
        "受理申领": "已受理",
        "办理领料": "已办理",
    }
    NEGATIVE_ACTIONS: list[str] = []

    # ------------------------------------------------------------ 列表加工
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

    def _decorate(self, entry: dict[str, Any]) -> None:
        funding = store.find("funding", entry.get("funding_id"))
        entry["拨款来源"] = funding.get("拨款来源") if funding else None
        entry["交付判断"] = self._delivery_verdict(entry)

    def _delivery_verdict(self, entry: dict[str, Any]) -> str:
        """核对该笔申领当前仍能交付，还是要等恢复。"""
        if entry.get("delivered"):
            return "已发料（旧支出可回查）"
        funding = store.find("funding", entry.get("funding_id"))
        frozen = bool(funding and funding.get("frozen"))
        if not frozen:
            return "可正常办理" if entry.get("accepted") else "待受理后办理"
        # 冻结期间
        if entry.get("accepted"):
            return "可交付（冻结前已受理）"
        return "等恢复（冻结期未受理）"

    # ---------------------------------------------------------------- 创建
    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        with store.edit(self.MODULE):
            entry, missing = self._create_entry(values)
            if entry is None:
                return None, missing
            rows = store.rows(self.MODULE)
            entry["登记编号"] = entry.get("登记编号") or f"REQ-{entry['id']:04d}"
            entry["funding_id"] = values.get("funding_id")
            entry["training_id"] = values.get("training_id")
            entry["accepted"] = False
            entry["delivered"] = False
            entry["accepted_batch"] = None
            entry["delivered_batch"] = None
            # 记录来源经费，恢复/换拨款后已核销旧支出仍可追到旧来源。
            entry["source_funding_id"] = values.get("funding_id")
        return entry, []

    # ---------------------------------------------------------------- 动作
    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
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
            frozen = bool(funding.get("frozen"))
            batch = funding.get("frozen_batch")

            if action == "受理申领":
                if entry.get("accepted"):
                    return None, f"申领 {entry.get('登记编号', '')} 已受理，不能重复受理"
                # 延期冻结挡住新的用款申请受理。
                if frozen:
                    return None, (
                        f"经费 {funding.get('拨款来源', '')} 处于延期冻结（批次 {batch}），"
                        "暂不受理新申领，须等恢复凭据后走原审批"
                    )
                entry["accepted"] = True
                entry["status"] = "已受理"
                entry["pending"] = True
                entry["abnormal"] = False
                return entry, f"申领 {entry.get('登记编号', '')} 已受理，可办理领料"

            if action == "办理领料":
                if entry.get("delivered"):
                    return None, f"申领 {entry.get('登记编号', '')} 已办理发料，不能重复办理"
                if not entry.get("accepted"):
                    if frozen:
                        return None, (
                            f"申领 {entry.get('登记编号', '')} 尚未受理，且经费处于延期冻结"
                            f"（批次 {batch}），须等恢复后走原审批再发料"
                        )
                    return None, f"申领 {entry.get('登记编号', '')} 尚未受理，须先受理再办理领料"
                amount = float(entry.get("申领金额") or 0.0)
                balance = float(funding.get("balance_amount") or 0.0)
                if amount > balance:
                    return None, (
                        f"经费余额 {balance} 元，"
                        f"不足申领金额 {amount} 元，请重新找可用拨款"
                    )
                entry["delivered"] = True
                entry["status"] = "已办理"
                entry["pending"] = False
                entry["abnormal"] = False
                entry["delivered_batch"] = batch

        # 跨模块：发料扣减经费余额，使用独立事务持久化。
        if action == "办理领料":
            with store.edit("funding"):
                f = store.find("funding", funding_id)
                amount = float(entry.get("申领金额") or 0.0)
                f["used_amount"] = round(float(f.get("used_amount") or 0.0) + amount, 2)
                f["balance_amount"] = round(float(f.get("balance_amount") or 0.0) - amount, 2)
            frozen_now = bool(store.find("funding", funding_id).get("frozen"))
            verdict = "冻结前已受理，材料照常交付" if frozen_now else "经费正常，发料完成"
            return entry, (
                f"申领 {entry.get('登记编号', '')} 已发料 {amount} 元（{verdict}），"
                "旧支出可回查来源经费"
            )

        return entry, f"{self.ENTITY}已{action}"

    def domain_snapshot(self) -> dict[str, Any]:
        base = super().domain_snapshot()
        rows = store.rows(self.MODULE)
        base["accepted"] = sum(1 for r in rows if r.get("accepted"))
        base["delivered"] = sum(1 for r in rows if r.get("delivered"))
        return base
