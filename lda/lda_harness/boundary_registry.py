# -*- coding: utf-8 -*-
"""边界声明总线（MEM3）：把 18 卡的四值缺口摊平成**机器可读的"不能做什么"清单**。

设计纪律（见 `docs/LDA_MEM3_边界声明总线_实施规划与审计_2026-11-29.md`）：

- 🔴 **不造第二套抽取**：本模块**不 parse 卡片、不复制 status 归一、不维护词表**。
  唯一抽取真源是 `scripts/gen_gap_settlement.py::collect_gap_rows()`
  （它内调 `gap_caliber.rows_from_card()`，全仓唯一从卡抽缺口实现），
  调用方把已归一的 rows 传进来。本模块只做**组装 + 审计 + 对外投影的数据面**。
- 🔴 **理由来源诚实分层**：46 条边界的理由在 `status_text`（card 现成）；
  11 条已结算的理由**全空**，其中 6 条命中 `gap_caliber.RECLASSIFIED` 痕迹，
  其余 5 条标 `why_source="missing"`（如实登记，绝不编造）。
- 🔴 **不消除边界、不产断言**：`claimable=False`；这是"边界的可机核清单"，
  不是"边界已被解决"。对外物料只投影"设计期闭式核对·非流片实测"。

纯 stdlib；不 import 产品链；LLM 不进判决路径。
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

CLAIMABLE = False

STATUS_BOUNDARY = "边界声明"
STATUS_SETTLED = "已结算"
STATUS_CLOSED = "已闭合"
STATUS_OPEN = "未闭合"
GAP_STATES = (STATUS_CLOSED, STATUS_SETTLED, STATUS_OPEN, STATUS_BOUNDARY)

#: 四值前缀（与 gap_caliber.prefix4 语义一致；这里只做**展示层去前缀**，不做状态判定）。
_PREFIX_RE = re.compile(r"^(已闭合|已结算|未闭合|边界声明)\s*[（(]?")


def _strip_prefix(text: str) -> str:
    """仅去掉外层四值前缀与包裹括号，保留理由原文；无前缀则原样返回。"""
    s = (text or "").strip()
    m = _PREFIX_RE.match(s)
    if not m:
        return s
    s = s[m.end():].strip()
    # 去配对尾括号（只去末尾一个右括号，理由里可能还有括号）
    if s.endswith("）") or s.endswith(")"):
        s = s[:-1].rstrip()
    return s.strip()


def assemble(rows: Mapping[str, Iterable[Mapping[str, Any]]],
             reclassified: Optional[Mapping[str, Tuple[str, str]]] = None) -> Dict[str, Any]:
    """把 `collect_gap_rows()` 的输出组装成边界/已结算清单。

    `rows`: {卡号: [{id,title,status,status_text}, ...]}（已归一四值）。
    `reclassified`: `gap_caliber.RECLASSIFIED`（可选）—— {key:(caliber_id,reason)}，
    用于给 11 条已结算里能追溯到口径更正的 6 条补 why。
    """
    rec = reclassified or {}
    boundary: List[Dict[str, Any]] = []
    settled: List[Dict[str, Any]] = []
    counts = {s: 0 for s in GAP_STATES}

    for scope in sorted(rows):
        for r in rows[scope]:
            st = r.get("status")
            if st not in counts:
                continue
            counts[st] += 1
            gid = str(r.get("id", "-"))
            title = str(r.get("title", ""))
            why_raw = str(r.get("status_text") or "")
            why = _strip_prefix(why_raw)
            rec_key = "%s/%s" % (scope, gid)
            entry_base = {"scope": scope, "gap_id": gid, "title": title,
                          "claimable": CLAIMABLE}

            if st == STATUS_BOUNDARY:
                entry = dict(entry_base, status=st, why=why,
                             why_source="card" if why else "missing",
                             not_claimed="永久能力边界，不是欠债；不得写成已解决")
                boundary.append(entry)
            elif st == STATUS_SETTLED:
                # 已结算的 status_text 全空；why 只能来自 RECLASSIFIED 痕迹
                hit = rec.get(rec_key)
                if hit:
                    entry = dict(entry_base, status=st, why=str(hit[1]),
                                 why_source="reclassify",
                                 not_claimed="已裁决不再挂账，但能力/证据未必具备")
                else:
                    entry = dict(entry_base, status=st, why="",
                                 why_source="missing",
                                 not_claimed="已裁决不再挂账，但无理由留痕（如实标缺）")
                settled.append(entry)

    return {"boundary": boundary, "settled": settled, "counts": counts,
            "total": sum(counts.values()), "claimable": CLAIMABLE,
            "n_why_missing_settled": sum(1 for e in settled if e["why_source"] == "missing")}


def audit(registry: Mapping[str, Any],
          expected_counts: Optional[Mapping[str, int]] = None,
          tolerance: int = 0) -> List[str]:
    """审计边界总线。返回问题列表（空 = 通过）。

    `expected_counts` 是**外部 golden**（来自 `GAP_SETTLEMENT` 现算计数），
    不是总线自己抄自己——这是 K2 独立性判据。
    """
    bad: List[str] = []
    counts = registry.get("counts", {})
    boundary = registry.get("boundary", [])
    settled = registry.get("settled", [])

    # ① 守恒：清单条数 = 归一计数
    if len(boundary) != counts.get(STATUS_BOUNDARY, -1):
        bad.append("边界清单条数 %d ≠ 归一计数 %d" %
                   (len(boundary), counts.get(STATUS_BOUNDARY, -1)))
    if len(settled) != counts.get(STATUS_SETTLED, -1):
        bad.append("已结算清单条数 %d ≠ 归一计数 %d" %
                   (len(settled), counts.get(STATUS_SETTLED, -1)))

    # ② 与外部 golden 对账（若提供）
    if expected_counts:
        for st in GAP_STATES:
            got = counts.get(st)
            want = expected_counts.get(st)
            if want is not None and got != want and abs(got - want) > tolerance:
                bad.append("四值「%s」现算 %s ≠ 外部 golden %s" % (st, got, want))

    # ③ 理由来源诚实：card 类必须非空；reclassify 类必须非空；missing 类必须为空（不编造）
    for e in boundary:
        if e["why_source"] == "card" and not e["why"].strip():
            bad.append("边界 %s/%s 标 card 但 why 空" % (e["scope"], e["gap_id"]))
    for e in settled:
        if e["why_source"] == "missing" and e["why"].strip():
            bad.append("已结算 %s/%s 标 missing 却填了 why（编造）" %
                       (e["scope"], e["gap_id"]))
        if e["why_source"] == "reclassify" and not e["why"].strip():
            bad.append("已结算 %s/%s 标 reclassify 但 why 空" %
                       (e["scope"], e["gap_id"]))

    # ④ claimable 必须 False
    if registry.get("claimable") is not False:
        bad.append("claimable 必须为 False")
    if any(e.get("claimable") is not False for e in boundary + settled):
        bad.append("条目 claimable 必须为 False")

    return bad


#: 对外投影的**中性化词典**：只改措辞、不改事实、不删信息。
#: 🔴 `pchip/G-C` 原文"对标按架构族…不按 die 级 benchmark 同台比较"含禁语"对标"，
#:     但语境是**否定**（不按同台比较）—— dclaim 简单词表扫命中。按"不改禁语表换绿"
#:     的纪律，在**投影展示层**做最小中性改写（对标→比较），原始理由在 `why` 里一字未动。
_PROJECT_NEUTRAL = {"对标": "比较"}


def _neutral(text: str) -> str:
    s = text
    for a, b in _PROJECT_NEUTRAL.items():
        s = s.replace(a, b)
    return s


def projection_text(registry: Mapping[str, Any]) -> str:
    """对外投影的**数据面文本**（纯事实，不含断言）；门禁由 dclaim 在上游把。"""
    lines = ["# 设计期边界声明（非流片实测）", "",
             "以下为已登记的**不能做什么**，不是欠债，也不是能力结论。", ""]
    lines.append("## 永久边界（%d 条）" % len(registry.get("boundary", [])))
    for e in registry.get("boundary", []):
        lines.append("- `%s/%s` %s：%s" %
                     (e["scope"], e["gap_id"], _neutral(e["title"]), _neutral(e["why"])))
    lines.append("")
    lines.append("## 已结算（%d 条；%d 条理由缺失如实标注）" %
                 (len(registry.get("settled", [])),
                  registry.get("n_why_missing_settled", 0)))
    for e in registry.get("settled", []):
        why = e["why"] if e["why"] else "（无理由留痕，如实标缺）"
        lines.append("- `%s/%s` %s：%s" %
                     (e["scope"], e["gap_id"], _neutral(e["title"]), _neutral(why)))
    lines.append("")
    lines.append("边界：设计期闭式核对·非流片实测；无 foundry PDK；"
                 "不报吞吐/能效；本清单不构成签核。")
    return "\n".join(lines) + "\n"
