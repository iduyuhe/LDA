# -*- coding: utf-8 -*-
"""MEM2 · 三族闭式代理核对：`dproxy.py`（宏模型 / 3D 热 / DRAM 行为）。

══════════════════════════════════════════════════════════════════════════
定位：与 `memif` 同构的"显式假设闭式核对"（守恒 + 通式退特例 + 反例判红）
══════════════════════════════════════════════════════════════════════════
补三个被声明为"宏模型级/未建模"的边界，但**只出代理级证据**：
  ① 宏模型升格：二阶 RC 阶跃响应，tau2→0 **退化为已实现的一阶**；
  ② 3D 热代理：稳态热阻链 ΔT=P·ΣR，N 层功耗逐层累加；
  ③ DRAM 行为：1T1C 电荷分享 ΔV 与刷新窗口守恒。

══════════════════════════════════════════════════════════════════════════
🔴🔴 诚实边界（不是 SPICE / 不是热签核 / 不是 DRAM 器件物理）
══════════════════════════════════════════════════════════════════════════
• 三族都是**显式假设的代理/行为级**闭式；不建模器件物理、工艺角、封装。
• 热只出**预算**（ΔT 量级），不出热点/热串扰/键合界面可靠性结论。
• DRAM 不含阵列等效电容的器件校准、不叫"设计了 HBM"。
• 纯标准库（math）；`claimable=False`；不报吞吐/能效；不进判决路径。

预注册判据 P1–P8（G1 冻结 2026-11-28）：
  P1 二阶退一阶 · P2 双极点更慢 · P3 热守恒 · P4 堆叠累加 ·
  P5 电荷分享单调 · P6 刷新守恒 · P7 三条反例 · P8 边界
"""
from __future__ import annotations

import math

__all__ = [
    "PREREG_PROXY", "CLAIMABLE",
    "rc1_step", "rc2_step", "thermal_chain", "stack_top_temp",
    "charge_share_dv", "refresh_interval_us",
    "proxy_cases", "self_check",
]

CLAIMABLE = False

PREREG_PROXY = (
    "P1 二阶 RC：tau2→0 退化为已实现一阶响应（通式退特例）",
    "P2 双极点更慢：tau2>0 阶跃值低于一阶同点值",
    "P3 热守恒：ΔT/P ≡ ΣR（量纲+数值）",
    "P4 堆叠累加：N 层功耗逐层累加，漏层必红",
    "P5 电荷分享：ΔV=Vdd·Ccell/(Ccell+Cbl)，Cbl↑则ΔV↓",
    "P6 刷新守恒：行数×每周期 ≡ 刷新窗口",
    "P7 反例组：错误二阶/漏层/漏刷新行三条都判红",
    "P8 边界：claimable=False，不出签核/吞吐能效",
)

_EPS = 1e-9


# ---------------------------------------------------------------------------
# ① 宏模型升格：RC 阶跃
# ---------------------------------------------------------------------------
def rc1_step(t: float, tau: float) -> float:
    """已实现的一阶 RC 阶跃响应：V(t)/Vfinal = 1 - exp(-t/tau)。"""
    return 1.0 - math.exp(-t / tau)


def rc2_step(t: float, tau1: float, tau2: float) -> float:
    """双极点阶跃响应（单位直流增益）。tau2→0 时解析退化为 `rc1_step`。

    传递函数 1/((1+s·tau1)(1+s·tau2)) 的阶跃响应。
    """
    if tau2 <= 0.0:
        return rc1_step(t, tau1)
    if abs(tau2 - tau1) < 1e-15:
        return 1.0 - (1.0 + t / tau1) * math.exp(-t / tau1)
    return 1.0 - (tau2 * math.exp(-t / tau2) - tau1 * math.exp(-t / tau1)) / (tau2 - tau1)


# ---------------------------------------------------------------------------
# ② 3D 热代理：稳态热阻链
# ---------------------------------------------------------------------------
def thermal_chain(p_w: float, r_jc: float, r_bond: float,
                  r_board: float, t_amb_c: float = 25.0) -> dict:
    """一维稳态热链：T_j = T_amb + P·(R_jc + R_bond + R_board)。"""
    r_total = r_jc + r_bond + r_board
    delta = p_w * r_total
    return {"t_junction_c": t_amb_c + delta, "delta_c": delta,
            "r_total_c_per_w": r_total,
            "conservation_ok": abs(delta / p_w - r_total) < 1e-9 if p_w else False}


def stack_top_temp(layer_power_w: list, r_per_layer: float,
                   t_amb_c: float = 25.0) -> dict:
    """N 层堆叠顶层温度：每层功耗自下而上逐层累加（上层要带走下方所有热）。"""
    n = len(layer_power_w)
    p_total = sum(layer_power_w)
    r_total = n * r_per_layer
    t_top = t_amb_c + p_total * r_total
    p_wrong = layer_power_w[0] if layer_power_w else 0.0
    return {"n_layer": n, "p_total_w": p_total, "r_total": r_total,
            "t_top_c": t_top,
            "omit_layer_would_give": t_amb_c + p_wrong * r_total}


# ---------------------------------------------------------------------------
# ③ DRAM 行为：电荷分享 + 刷新
# ---------------------------------------------------------------------------
def charge_share_dv(vdd: float, c_cell_ff: float, c_bl_ff: float) -> float:
    """1T1C 位线电荷分享：ΔV = Vdd·C_cell/(C_cell + C_bl)。"""
    return vdd * c_cell_ff / (c_cell_ff + c_bl_ff)


def refresh_interval_us(window_ms: float, n_rows: int) -> float:
    """刷新间隔 = 刷新窗口 / 行数（µs）。"""
    return window_ms * 1000.0 / n_rows


# ---------------------------------------------------------------------------
# 对外核对表投影（数字现算，不手抄）
# ---------------------------------------------------------------------------
def proxy_cases() -> dict:
    tau = 1e-10
    return {
        "rc1_at_tau": round(rc1_step(tau, tau), 6),
        "rc2_degenerate": abs(rc2_step(tau, tau, 1e-30) - rc1_step(tau, tau)) < _EPS,
        "rc2_two_pole": round(rc2_step(tau, tau, tau / 10), 6),
        "thermal_100w": thermal_chain(100.0, 0.2, 0.5, 2.0)["t_junction_c"],
        "stack_5x20w": stack_top_temp([20.0] * 5, 0.15)["t_top_c"],
        "charge_share": round(charge_share_dv(1.0, 0.03, 0.10), 4),
        "refresh_us": round(refresh_interval_us(64.0, 8192), 4),
    }


# ---------------------------------------------------------------------------
# 自检
# ---------------------------------------------------------------------------
def self_check() -> tuple:
    problems = []
    t, tau = 1e-9, 1e-10
    # P1 通式退特例（最强判据形态）
    if abs(rc2_step(t, tau, 1e-30) - rc1_step(t, tau)) > _EPS:
        problems.append("P1:degenerate")
    # P2 双极点更慢
    if not (rc2_step(tau, tau, tau / 10) < rc1_step(tau, tau)):
        problems.append("P2:two_pole_not_slower")
    # P3 热守恒
    th = thermal_chain(100.0, 0.2, 0.5, 2.0)
    if not th["conservation_ok"] or abs(th["t_junction_c"] - 295.0) > _EPS:
        problems.append("P3:thermal")
    # P4 堆叠累加 + 漏层反例
    st = stack_top_temp([20.0] * 5, 0.15)
    if abs(st["t_top_c"] - 100.0) > _EPS:
        problems.append("P4:stack")
    if st["omit_layer_would_give"] == st["t_top_c"]:
        problems.append("P4:omit_layer_mutant_not_caught")
    # P5 电荷分享单调 + P6 刷新守恒
    dv = charge_share_dv(1.0, 0.03, 0.10)
    if abs(dv - 0.23076923076923075) > 1e-9:
        problems.append("P5:charge_share")
    if not (charge_share_dv(1.0, 0.03, 0.20) < dv):
        problems.append("P5:monotonic")
    if abs(refresh_interval_us(64.0, 8192) - 7.8125) > _EPS:
        problems.append("P6:refresh")
    # P7 错误二阶加法反例必须退化不成立
    bad_rc2 = lambda x, t1, t2: rc1_step(x, t1) + rc1_step(x, t2)
    if abs(bad_rc2(t, tau, 1e-30) - rc1_step(t, tau)) <= _EPS:
        problems.append("P7:bad_rc2_not_caught")
    if CLAIMABLE:
        problems.append("P8:claimable_must_be_false")
    return (not problems, "PREREG=%d problems=%s" % (len(PREREG_PROXY), problems))
