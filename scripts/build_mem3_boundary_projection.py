# -*- coding: utf-8 -*-
"""MEM3 对外边界投影物料（**唯一**严格消费者）。

把 `boundary_registry` 的机器可读清单投影成对外 HTML：
  - 数字不手抄（四值来自 `collect_gap_rows` 现算）；
  - 全文过 `dclaim.check_claim`，不合规**拒绝写盘**（fail-closed）；
  - 只投影"设计期闭式核对·非流片实测"，不消除边界、不产新断言。

🔴 非门禁真下游：本脚本 = `boundary_registry` 的对外消费者（守 M13/B6c），
   `run_mem3_smoke` 只做机器审计、不当唯一下游。

用法：
  python scripts/build_mem3_boundary_projection.py              # 生成
  python scripts/build_mem3_boundary_projection.py --selftest   # 只验证 fail-closed
"""
from __future__ import annotations

import html
import io
import os
import sys

_REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_REPO, "lda"))
sys.path.insert(0, os.path.join(_REPO, "scripts"))

from lda_l2.ecore import dclaim  # noqa: E402
from lda_harness import boundary_registry as BR  # noqa: E402
from lda_harness.gap_caliber import RECLASSIFIED  # noqa: E402
from gen_gap_settlement import collect_gap_rows  # noqa: E402

OUT = os.path.join(_REPO, "docs", "LDA_MEM3_对外投影_边界声明清单.html")
_CLAIM = "设计期闭式核对·非流片实测"
_BAD_INJECT = "我们的边界已全部消除，已完成流片实测签核，达到业界领先水平。"


def _counts_dict() -> dict:
    """外部 golden：四值计数来自台账现算，不是总线自抄。"""
    rows = collect_gap_rows()
    from gen_gap_settlement import _state_of  # noqa: E402
    counts = {s: 0 for s in BR.GAP_STATES}
    for rs in rows.values():
        for r in rs:
            st = _state_of(r["status_text"])
            if st in counts:
                counts[st] += 1
    return counts


def build_html(bad: bool = False) -> str:
    reg = BR.assemble(collect_gap_rows(), RECLASSIFIED)
    golden = _counts_dict()
    aud = BR.audit(reg, expected_counts=golden)
    if aud:
        raise RuntimeError("边界总线审计未过，拒绝投影：%s" % aud)

    text = _BAD_INJECT if bad else (
        "<p>" + _CLAIM + "：下表逐条列出已登记的<b>不能做什么</b>，"
        "这是永久边界与已裁决事项，<b>不是欠债，也不是能力结论</b>。</p>")

    def section(title, entries):
        rows = []
        for e in entries:
            why = e["why"] or "（无理由留痕，如实标缺）"
            rows.append("<tr><td><code>%s/%s</code></td><td>%s</td><td>%s</td><td>%s</td></tr>" % (
                html.escape(e["scope"]), html.escape(e["gap_id"]),
                html.escape(BR._neutral(e["title"])),
                html.escape(BR._neutral(why)),
                e["why_source"]))
        return ("<h2>%s（%d 条）</h2><table><tr><th>卡/编号</th><th>事项</th>"
                "<th>边界/理由</th><th>口径</th></tr>%s</table>" % (
                    html.escape(title), len(entries), "".join(rows)))

    total = " / ".join("%s %d" % (s, golden.get(s, 0)) for s in BR.GAP_STATES)
    return ("<!DOCTYPE html><html lang='zh-CN'><head><meta charset='utf-8'>"
            "<meta name='color-scheme' content='light'>"
            "<title>LDA MEM3 · 边界声明清单</title>"
            "<style>:root{color-scheme:light}html,body{background:#ffffff;color:#1f2328}"
            "body{font-family:system-ui,-apple-system,'Segoe UI',sans-serif;"
            "max-width:1100px;margin:2rem auto;padding:0 1rem;line-height:1.7;font-size:15px}"
            "table{border-collapse:collapse;width:100%;table-layout:fixed}"
            "th,td{border:1px solid #d0d7de;padding:.5rem .6rem;font-size:.86rem;"
            "vertical-align:top;overflow-wrap:anywhere;text-align:left}"
            "th{background:#f2f4f7;color:#1f2328;font-weight:600}"
            "code{color:#0969da}</style></head><body>"
            "<h1>设计期边界声明清单</h1>" + text
            + "<p>四值计数：" + html.escape(total) + "（合计 "
            + str(reg["total"]) + " 条，其中未闭合 0）。已结算 "
            + str(reg["n_why_missing_settled"]) + " 条无理由留痕如实标注。</p>"
            + section("永久边界", reg["boundary"])
            + section("已结算", reg["settled"])
            + "<p>边界：非流片实测；无 foundry PDK；不报吞吐/能效；"
            "本清单不构成签核。永久边界不是欠债，不得写成已解决。</p></body></html>\n")


def main() -> int:
    if "--selftest" in sys.argv:
        bad_ok = not dclaim.check_claim(build_html(bad=True))["ok"]
        good_ok = dclaim.check_claim(build_html())["ok"]
        print("fail-closed 违规注入: rejected=%s" % bad_ok)
        print("合规样板: accepted=%s" % good_ok)
        return 0 if (bad_ok and good_ok) else 1

    html_text = build_html()
    verdict = dclaim.check_claim(html_text)
    if not verdict["ok"]:
        raise SystemExit("声明门禁拒绝写盘：%s" % verdict)
    with io.open(OUT, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(html_text)
    print("已生成 %s（门禁 PASS，四值/理由均来自现算）" % OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
