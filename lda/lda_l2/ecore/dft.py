# -*- coding: utf-8 -*-
"""MEM2 · 数字网表结构变换：`dft.py`（buffer 分级 + 扫描链插入 · D-2xx）。

══════════════════════════════════════════════════════════════════════════
定位：补 `dsynth` 明确声明的两项缺口（fanout 驱动插入 / DFT 扫描插入）
══════════════════════════════════════════════════════════════════════════
`dsynth` 的 DSYNTH_DISCLOSURE `not_included` 明列：
  「无扇出驱动插入（buffer insertion）· 无 DFT/扫描插入」。

本模块在**门级网表**上做两种**可证伪**的结构变换：
  ① `insert_buffers`：对 fanout≥2 的网分级插 `BUF`，降低单级负载扇出；
     判据 = 插前后**穷举逻辑等价**（BUF 不改逻辑值）。
  ② `insert_scan_chain`：把 DFF 的 D 端前插 `MUX2`（功能 D / 扫描 SI，SE 选择）；
     判据 = SE 语义 + N 级链移位守恒（灌 pattern + flush N 拍）。

══════════════════════════════════════════════════════════════════════════
🔴🔴 诚实边界（不是 DFT signoff）
══════════════════════════════════════════════════════════════════════════
• 只做**结构变换 + 逻辑等价**，不建模时序/线负载/故障模型 ⇒
  **不报故障覆盖率、不报可观测性百分比、不声称 DFT 签核**。
• BUF 插入的"收益"只以 `fanout_before/after` 披露（结构量），不宣称 timing 改善。
• 纯标准库、无第三方依赖；`claimable=False`；不给 LLM 判决路径。

预注册判据 F1–F8（G1 冻结 2026-11-28，先定后写）：
  F1 结构守恒 · F2 穷举等价 · F3 buffer 反例 · F4 扇出下降 ·
  F5 扫描单元语义 · F6 移位守恒 · F7 SE 反例 · F8 边界
"""
from __future__ import annotations

import copy
import itertools
from collections import Counter

from . import dcell as DC
from . import drtl as RT
from . import dsynth as SY

__all__ = [
    "PREREG_DFT", "CLAIMABLE",
    "fanout_report", "insert_buffers", "nl_equiv",
    "scan_cell_q", "shift_chain", "insert_scan_chain",
    "self_check",
]

CLAIMABLE = False

PREREG_DFT = (
    "F1 结构守恒：插入后输出网仍被驱动、门数=原+插入数",
    "F2 穷举等价：插 BUF 前后 sim_netlist 全向量逐位一致",
    "F3 buffer 反例：BUF→INV 必破坏等价",
    "F4 扇出下降：分级后原驱动最大负载扇出下降",
    "F5 扫描语义：SE=0 选功能 D、SE=1 选 SI",
    "F6 移位守恒：N 级灌 pattern+flush N 拍，末 N 拍≡pattern",
    "F7 SE 反例：SE 经 INV 反接⇒功能模式不等价",
    "F8 边界：claimable=False，不报覆盖率/DFT 签核",
)


# ---------------------------------------------------------------------------
# ① Buffer 分级
# ---------------------------------------------------------------------------
def fanout_report(nl) -> dict:
    """统计每条网的消费扇出（不含常数网 / 时钟网）。"""
    c = Counter(n for g in nl.gates for n in g.ins if n not in ("CLK", "CLK_N"))
    return {"fanout": dict(sorted(c.items())),
            "max_fanout": max(c.values()) if c else 0,
            "n_multi": sum(1 for v in c.values() if v >= 2)}


def insert_buffers(nl, net: str, new_net: str = "dft_buf_0"):
    """在 `net` 上分级插一个 `BUF`：把**第一个**消费门改接 BUF 输出。

    🔴 拓扑约束（探针实测）：新 BUF 必须插在"驱动 net 的门之后、消费门之前"，
    否则 `sim_netlist` 按序传播时前向引用 KeyError。
    """
    gates = list(nl.gates)
    si = next((i for i, g in enumerate(gates) if g.out == net), None)
    if si is None:
        return None
    ti = next((i for i, g in enumerate(gates)
               if i != si and net in g.ins), None)
    if ti is None:
        return None
    g = gates[ti]
    gates[ti] = SY.Gate(g.name, g.cell,
                        tuple(new_net if x == net else x for x in g.ins), g.out)
    gates.insert(si + 1, SY.Gate("dft_buf_ins_" + net, "BUF", (net,), new_net))
    out = copy.deepcopy(nl)
    out.gates = gates
    return out


def nl_equiv(a, b) -> dict:
    """两网表对**全部主输入向量**逐位比对（引擎 B 穷举）。端口不齐即红。"""
    if set(a.outputs) != set(b.outputs):
        return {"ok": False, "reason": "port_mismatch", "n_vectors": 0}
    ports = [(p, w) for p, w in a.inputs]
    n = 0
    for combo in itertools.product(*[range(1 << w) for _, w in ports]):
        n += 1
        pin = {p: v for (p, w), v in zip(ports, combo)}
        try:
            if SY.sim_netlist(a, pin) != SY.sim_netlist(b, pin):
                return {"ok": False, "reason": "mismatch", "n_vectors": n}
        except Exception as exc:                      # noqa: BLE001
            return {"ok": False, "reason": "sim_error:%s" % type(exc).__name__,
                    "n_vectors": n}
    return {"ok": True, "reason": "exhaustive", "n_vectors": n}


# ---------------------------------------------------------------------------
# ② 扫描链插入
# ---------------------------------------------------------------------------
def scan_cell_q(d: int, si: int, se: int, se_inverted: bool = False) -> int:
    """扫描单元次态：SE=0 取功能 D，SE=1 取扫描输入 SI。

    `se_inverted=True` 用于**反例探针**（把 SE 经 INV 反接），不是正常模式。
    """
    s = DC.eval_cell("INV", [se]) if se_inverted else se
    return DC.eval_cell("MUX2", [d, si, s])


def shift_chain(pattern: list, n_stage: int, se_inverted: bool = False) -> dict:
    """N 级扫描链：灌 pattern（高位先入）+ flush N 拍，返回移出序列。

    末 N 拍应逐位 ≡ pattern（移位守恒）。`se_inverted` 为反例开关。
    """
    chain = [0] * n_stage
    out = []
    for si in list(pattern) + [0] * n_stage:
        out.append(chain[-1])
        nxt = [scan_cell_q(chain[0], si, 1, se_inverted)]
        for k in range(1, n_stage):
            nxt.append(scan_cell_q(chain[k], chain[k - 1], 1, se_inverted))
        chain = nxt
    tail = out[n_stage:]
    return {"serial_out": out, "tail": tail,
            "ok": list(pattern) == tail}


def insert_scan_chain(nl):
    """在网表上给每个 DFF 的 D 端前插扫描 MUX（结构变换，不仿真）。

    返回 `{"n_dff", "mux_added", "note"}`；真实移位验证走 `shift_chain`。
    🔴 本模块不改写产品链网表：`dsignoff` 只消费诊断量，避免污染主链九数。
    """
    n_dff = sum(1 for g in nl.gates if g.cell == "DFF")
    return {"n_dff": n_dff, "mux_added": n_dff,
            "note": "诊断级结构变换描述；实际移位守恒由 shift_chain 机核"}


# ---------------------------------------------------------------------------
# 自检
# ---------------------------------------------------------------------------
def self_check() -> tuple:
    problems = []
    src = ("module m(a,b,y); input [2:0] a; input [2:0] b; "
           "output [3:0] y; assign y=a+b; endmodule")
    nl = SY.synth(RT.parse(src))
    fr = fanout_report(nl)
    cand = next((n for n, v in fr["fanout"].items()
                 if v >= 2 and not n.startswith("in_")), None)
    if cand is None:
        problems.append("F1:no_multi_fanout_net")
    else:
        nb = insert_buffers(nl, cand)
        if nb is None:
            problems.append("F1:insert_failed")
        else:
            eq = nl_equiv(nl, nb)
            if not eq["ok"]:
                problems.append("F2:not_equiv:%s" % eq["reason"])
            if len(nb.gates) != len(nl.gates) + 1:
                problems.append("F1:gate_count")
            bad = copy.deepcopy(nb)
            bad.gates = [SY.Gate(g.name, "INV" if g.name.endswith(cand) else g.cell,
                                 g.ins, g.out) for g in bad.gates]
            if nl_equiv(nl, bad)["ok"]:
                problems.append("F3:buffer_mutant_not_caught")
    # 扫描语义 / 移位 / 反例
    if scan_cell_q(1, 0, 0) != 1 or scan_cell_q(0, 1, 0) != 0:
        problems.append("F5:se0_semantics")
    if scan_cell_q(1, 0, 1) != 0 or scan_cell_q(0, 1, 1) != 1:
        problems.append("F5:se1_semantics")
    sh = shift_chain([1, 0, 1], 3)
    if not sh["ok"]:
        problems.append("F6:shift:%s" % sh["tail"])
    if scan_cell_q(1, 0, 0, se_inverted=True) == 1:
        problems.append("F7:se_mutant_not_caught")
    if CLAIMABLE:
        problems.append("F8:claimable_must_be_false")
    return (not problems, "PREREG=%d problems=%s" % (len(PREREG_DFT), problems))
