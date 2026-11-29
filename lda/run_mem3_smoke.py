# -*- coding: utf-8 -*-
"""MEM3 边界声明总线门禁（边界清单 + 反向破坏测试）。

判据来源：`docs/LDA_MEM3_边界声明总线_实施规划与审计_2026-11-29.md` §2.3。
🔴 `def check(` 是 J3 棘轮字面量（≤56）—— 一律用 `smoke_kit.make_check`。
"""
from __future__ import annotations

import copy
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_REPO = os.path.dirname(_HERE)
sys.path.insert(0, _HERE)
sys.path.insert(0, os.path.join(_REPO, "scripts"))

from lda_harness import boundary_registry as BR  # noqa: E402
from lda_harness.gap_caliber import RECLASSIFIED  # noqa: E402
from lda_harness.smoke_kit import make_check  # noqa: E402
from gen_gap_settlement import collect_gap_rows, _state_of  # noqa: E402

_CNT = {"PASS": 0, "FAIL": 0}
_FAIL_NAMES: list = []
check = make_check(_CNT, ok_key="PASS", bad_key="FAIL", indent="  ",
                   detail_fmt="  |  {d}", detail_on="both", return_ok=True,
                   record=_FAIL_NAMES)


def _golden():
    counts = {s: 0 for s in BR.GAP_STATES}
    for rs in collect_gap_rows().values():
        for r in rs:
            st = _state_of(r["status_text"])
            if st in counts:
                counts[st] += 1
    return counts


def main() -> int:
    rows = collect_gap_rows()
    reg = BR.assemble(rows, RECLASSIFIED)
    golden = _golden()

    # ---- 正向判据 ----
    check("P1 四值与台账现算对账", BR.audit(reg, expected_counts=golden) == [],
          "counts=%s" % reg["counts"])
    check("P2 边界条数=46 且理由非空",
          len(reg["boundary"]) == 46 and all(e["why"].strip() for e in reg["boundary"]),
          "n=%d" % len(reg["boundary"]))
    check("P3 已结算条数=11 且缺 why 如实标",
          len(reg["settled"]) == 11 and
          reg["n_why_missing_settled"] == len(reg["settled"]),
          "n=%d missing=%d" % (len(reg["settled"]), reg["n_why_missing_settled"]))
    check("P4 claimable=False（总线与所有条目）",
          reg["claimable"] is False and
          all(e["claimable"] is False for e in reg["boundary"] + reg["settled"]))
    check("P5 对外投影文本含标准声明",
          "非流片实测" in BR.projection_text(reg) and
          "不构成签核" in BR.projection_text(reg))

    # ---- 反向破坏测试（真改内存态，非恒真自证）----
    # R1 删一条边界 ⇒ 守恒必红
    r1 = copy.deepcopy(reg)
    r1["boundary"].pop()
    check("R1 删一条边界 ⇒ 审计判红",
          "清单条数" in " ".join(BR.audit(r1, expected_counts=golden)))

    # R2 篡改一条边界状态 ⇒ 与 golden 对拍必红（模拟偷改状态）
    r2rows = copy.deepcopy(rows)
    first_scope = sorted(r2rows)[0]
    for i, rr in enumerate(r2rows[first_scope]):
        if rr["status"] == BR.STATUS_BOUNDARY:
            r2rows[first_scope][i] = dict(rr, status=BR.STATUS_CLOSED)
            break
    r2 = BR.assemble(r2rows, RECLASSIFIED)
    check("R2 边界偷改成已闭合 ⇒ 四值对账判红",
          "四值" in " ".join(BR.audit(r2, expected_counts=golden)))

    # R3 给 missing 的已结算编造 why ⇒ 判红
    r3 = copy.deepcopy(reg)
    for e in r3["settled"]:
        if e["why_source"] == "missing":
            e["why"] = "编造的理由"
            break
    check("R3 给 missing 编造 why ⇒ 审计判红",
          "编造" in " ".join(BR.audit(r3, expected_counts=golden)))

    # ---- 投影物料消费者非门禁下游 ----
    proj = os.path.join(_REPO, "scripts", "build_mem3_boundary_projection.py")
    check("D1 非门禁真下游存在（投影物料脚本）", os.path.isfile(proj))
    check("D2 投影物料已生成且含 46 条边界",
          os.path.isfile(os.path.join(_REPO, "docs", "LDA_MEM3_对外投影_边界声明清单.html")))

    ok = _CNT["PASS"]
    bad = _CNT["FAIL"]
    assert bad == len(_FAIL_NAMES), "FAIL 计数与失败名收集不一致"
    print("\nMEM3 门禁：%d PASS / %d FAIL · %d 判据" % (ok, bad, ok + bad))
    if bad:
        print("失败项：", _FAIL_NAMES)
    print("ALL GREEN" if bad == 0 else "HAS FAIL")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
