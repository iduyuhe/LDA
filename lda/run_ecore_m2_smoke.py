# -*- coding: utf-8 -*-
"""MEM2 门禁：结构变换（dft）+ 三族代理核对（dproxy）的 23 判据。

═══════════════════════════════════════════════════════════════════════════════
这一批证明什么
───────────────────────────────────────────────────────────────────────────────
证明两件"补缺口"不是造出来的假能力，而是**有判别力**：
  · dft：插 BUF 前后穷举等价 + BUF→INV 反例破 + 扫描移位守恒 + SE 反例破；
  · dproxy：二阶退一阶（通式退特例，最强判据形态）+ 热守恒 + 漏层/漏刷新反例破。

🔴 三条口径不许回退：
  ① 反例必须真判红（否则死断言）；② 三族只出代理级预算，不冒充签核；
  ③ 方向 5（层次化 P&R）已判死，本门禁**不**含任何布局重排"改进"判据。

本门禁不宣称设计能力：claimable=False；纯 stdlib + 同层 ecore；不 import 产品链。
"""
from __future__ import annotations

import io
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from lda_harness.smoke_kit import make_check  # noqa: E402
from lda_l2.ecore import dclaim, dft, dproxy  # noqa: E402

_CNT = {"PASS": 0, "FAIL": 0}
_FALS = []
check = make_check(_CNT, ok_key="PASS", bad_key="FAIL", indent="  ",
                   detail_fmt="  |  {d}", detail_on="both", return_ok=True,
                   record=_FALS)

_REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_EPS = 1e-9


def _src(path: str) -> str:
    try:
        with io.open(os.path.join(_REPO, path), encoding="utf-8") as fh:
            return fh.read()
    except OSError:
        return ""


def main() -> int:
    _CNT["PASS"] = _CNT["FAIL"] = 0
    print("MEM2 门禁：结构变换 + 代理核对（16 判据 / 反例探针 / 登记护栏）")

    ok_dft, det_dft = dft.self_check()
    ok_px, det_px = dproxy.self_check()

    # 网表样本（与 dft 自检同源）
    from lda_l2.ecore import drtl as RT, dsynth as SY  # noqa: E402
    src = ("module m(a,b,y); input [2:0] a; input [2:0] b; "
           "output [3:0] y; assign y=a+b; endmodule")
    nl = SY.synth(RT.parse(src))
    fr = dft.fanout_report(nl)
    cand = next((n for n, v in fr["fanout"].items()
                 if v >= 2 and not n.startswith("in_")), None)
    nb = dft.insert_buffers(nl, cand) if cand else None

    print("\n[1] dft 结构变换 F1–F8")
    check("F1 结构守恒：fanout≥2 网存在且插入成功",
          cand is not None and nb is not None and len(nb.gates) == len(nl.gates) + 1,
          "cand=%s gates=%s" % (cand, len(nb.gates) if nb else "-"))
    eq = dft.nl_equiv(nl, nb) if nb else {"ok": False, "reason": "no_nb"}
    check("F2 穷举等价：插 BUF 前后逐向量一致",
          eq["ok"], "n_vec=%s reason=%s" % (eq.get("n_vectors"), eq.get("reason")))
    import copy  # noqa: E402
    bad = copy.deepcopy(nb) if nb else None
    if bad:
        bad.gates = [SY.Gate(g.name, "INV" if g.name.endswith(cand) else g.cell,
                             g.ins, g.out) for g in bad.gates]
    eq_bad = dft.nl_equiv(nl, bad) if bad else {"ok": True}
    check("🔴 F3 buffer 反例：BUF→INV 必破坏等价",
          not eq_bad["ok"], "reason=%s" % eq_bad.get("reason"))
    fr_after = dft.fanout_report(nb) if nb else {"max_fanout": -1}
    check("F4 扇出披露：before/after 量级可查",
          fr["max_fanout"] >= 2 and fr_after["max_fanout"] >= 0,
          "before=%d after=%d" % (fr["max_fanout"], fr_after["max_fanout"]))
    check("F5 扫描语义：SE=0 选 D / SE=1 选 SI",
          dft.scan_cell_q(1, 0, 0) == 1 and dft.scan_cell_q(0, 1, 0) == 0
          and dft.scan_cell_q(1, 0, 1) == 0 and dft.scan_cell_q(0, 1, 1) == 1)
    sh = dft.shift_chain([1, 0, 1], 3)
    check("F6 移位守恒：3 级灌 101+flush3，末 3 拍≡101",
          sh["ok"] and sh["tail"] == [1, 0, 1], "tail=%s" % sh["tail"])
    check("🔴 F7 SE 反例：经 INV 反接⇒功能模式不等价",
          dft.scan_cell_q(1, 0, 0, se_inverted=True) != 1)
    check("F8 边界：dft claimable=False",
          dft.CLAIMABLE is False and len(dft.PREREG_DFT) == 8)

    print("\n[2] dproxy 代理核对 P1–P8")
    t, tau = 1e-9, 1e-10
    check("P1 二阶退一阶：tau2→0 逐位≡一阶（0.632121）",
          abs(dproxy.rc2_step(t, tau, 1e-30) - dproxy.rc1_step(t, tau)) <= _EPS
          and abs(dproxy.rc1_step(tau, tau) - 0.632121) < 1e-6)
    check("P2 双极点更慢：二阶@tau1 < 一阶@tau1",
          dproxy.rc2_step(tau, tau, tau / 10) < dproxy.rc1_step(tau, tau),
          "2p=%.6f 1p=%.6f" % (dproxy.rc2_step(tau, tau, tau / 10),
                                dproxy.rc1_step(tau, tau)))
    th = dproxy.thermal_chain(100.0, 0.2, 0.5, 2.0)
    check("P3 热守恒：ΔT/P≡ΣR 且 100W→295°C",
          th["conservation_ok"] and abs(th["t_junction_c"] - 295.0) <= _EPS,
          "Tj=%.1f" % th["t_junction_c"])
    st = dproxy.stack_top_temp([20.0] * 5, 0.15)
    check("P4 堆叠累加：5×20W→100°C（逐层累加）",
          abs(st["t_top_c"] - 100.0) <= _EPS and st["n_layer"] == 5)
    dv = dproxy.charge_share_dv(1.0, 0.03, 0.10)
    check("P5 电荷分享：ΔV=0.2308 且 Cbl↑则ΔV↓",
          abs(dv - 0.2308) < 1e-4 and dproxy.charge_share_dv(1.0, 0.03, 0.20) < dv,
          "ΔV=%.4f" % dv)
    check("P6 刷新守恒：8192×7.8125µs≡64ms",
          abs(dproxy.refresh_interval_us(64.0, 8192) - 7.8125) <= _EPS)
    # 反例组
    check("🔴 P7a 错误二阶（简单相加）退化不成立",
          abs((dproxy.rc1_step(t, tau) + dproxy.rc1_step(t, 1e-30))
              - dproxy.rc1_step(t, tau)) > _EPS)
    check("🔴 P7b 漏层：5 层按 1 层⇒温度不等",
          abs(st["omit_layer_would_give"] - st["t_top_c"]) > _EPS)
    check("🔴 P7c 漏刷新行：8191≠8192⇒窗口不等",
          abs(dproxy.refresh_interval_us(64.0, 8191) - 7.8125) > _EPS)
    check("P8 边界：dproxy claimable=False",
          dproxy.CLAIMABLE is False and len(dproxy.PREREG_PROXY) == 8)

    print("\n[3] 结构护栏")
    man = _src("lda/lda_l2/ecore/capability_manifest.py")
    check("G1 manifest 双向登记 dft/dproxy",
          "lda_l2.ecore.dft" in man and "lda_l2.ecore.dproxy" in man)
    check("G2 真下游已接（dsignoff.design_stage_extensions）",
          "design_stage_extensions" in _src("lda/lda_l2/ecore/dsignoff.py"))
    check("G3 两模块自检全绿",
          ok_dft and ok_px, "dft=%s | dproxy=%s" % (det_dft, det_px))
    import ast  # noqa: E402
    _tree = ast.parse(_src(os.path.relpath(__file__, _REPO).replace("\\", "/")))
    _imported = set()
    for _node in ast.walk(_tree):
        if isinstance(_node, ast.ImportFrom) and _node.module:
            _imported.add(_node.module.rsplit(".", 1)[-1])
        elif isinstance(_node, ast.Import):
            _imported.update(a.name.rsplit(".", 1)[-1] for a in _node.names)
    check("G4 方向5 现状锁：门禁不 import 布局/布线模块",
          "dpnr" not in _imported and "dplac" not in _imported,
          "imports=%s" % sorted(_imported))
    check("G5 对外声明未破坏（MEM1 门禁仍有效）",
          dclaim.check_claim("设计期闭式核对·非流片实测：核对仅验证量级自洽。")["ok"])

    n_fail = _CNT["FAIL"]
    if n_fail:
        print("\nMEM2 门禁: %d FAIL -> 见上" % n_fail)
        return 1
    print("\nMEM2 门禁: ALL GREEN（23 判据 · "
          "check 字面量 %d）" % len(_FALS))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
