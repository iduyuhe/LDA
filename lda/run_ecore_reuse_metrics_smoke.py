# -*- coding: utf-8 -*-
"""S5 门禁：**基础复用度量**（R1 / R2 / R3）—— 把规划 §三 的三个指标变成机器守。

═══════════════════════════════════════════════════════════════════════════════
为什么存在（血案：治病的阶段又犯了同一个病）
═══════════════════════════════════════════════════════════════════════════════
`docs/PLAN_foundation_2026-11.md` 诊断出「新能力全在孤岛上」，并定了三条可机核指标
（R1 零入度占比 / R2 入度中位 / R3 新模块首版有非门禁下游）+ 一条纪律
「每轮收尾加一次依赖图体检」。**但三个指标从未固化成门禁**，只在规划里算过一次。

结果：S1–S4 加了 6 个模块，其中 **4 个一出生就是零入度**（`dliberty`/`ddef`/`db3_trunk`/
`dxcheck`），另外 2 个的下游本身也是孤岛 ⇒ **R3 = 0/6**；零入度从 26/72 涨到 30/78。
**这正是规划 §1.2 描述的病，在「治它」的过程中又长了一遍。**

本门禁做的事：把度量**固化**（脚本入库、口径写死、每次 CI 都打印），并把「债务」变成
**冻结上限**而不是可自由增长的注释。

───────────────────────────────────────────────────────────────────────────────
口径（必须写死，否则数字之间不可比）
───────────────────────────────────────────────────────────────────────────────
· 范围：`lda_l2/ecore/*.py`（不含 `__init__.py`）
· 边：AST `ImportFrom`，兼容 ① 相对 `from .x import y` / `from . import x`
      ② 绝对 `from lda_l2.ecore.x import y` / `from lda_l2.ecore import x`
· 入度 = **引用它的不同模块数**（同模块多条 import 只算 1）
· 不统计门禁（门禁在 `lda/`，不在本图内）⇒ R3 的分母天生不含「门禁消费者」

🔴 **口径警示**：规划正文自报基线「21/72=29%、中位 2、均值 3.32」，用本脚本复算基线
（`git archive ae369fb`）得「26/72=36%、中位 1、均值 3.00」。**跨口径绝对值不可比** ——
规划 §1.5 自己就栽过一次同类口径错（62/86% → 21/29%）。所以本门禁只做**同口径**的
「不倒退」约束，不引用规划里的绝对值。

───────────────────────────────────────────────────────────────────────────────
棘轮纪律（只许收紧）
───────────────────────────────────────────────────────────────────────────────
· `ZERO_MAX` 只降不升 · `MEDIAN_MIN` 只升不降 · `GE3_MIN` 只升不降
· `ZERO_ALLOWED` 是**冻结集合**：任何模块**新**变成零入度 ⇒ 必红（删模块/改依赖忘了接回）
· `R3_DEBT` 是**冻结债务表**：精确相等才算过 ⇒ 债务缩小了必须同步删表（强制收口），
  债务变大了必红。每条债务必须写「到期里程碑 + 理由」。
· R3 的消费者口径是**全仓**（`lda_l2/**` + `lda_webui/` + `scripts/`，排除
  `run_*_smoke.py` 与 `__init__.py`）—— 债务理由写的就是「webui 只读端点」，
  只在 ecore 内部数则**按定义还不掉**（v0.9.368 修）。R1/R2 仍是包内口径。
· 白名单（`TOPLEVEL_ALLOW`）**登记 ≠ 免检**：必须双向完备（写了必须真的零入度）+ 理由非空。

诚实边界
────────
· 本门禁只看**静态 import 图**，看不出「import 了但从不调用」——那种空洞由
  `run_reachability_smoke`（零引用函数）与 R3 的调用点判据（后续）分担。
· 入度 0 不等于「没用」：顶层流程与注册表天然被门禁/人读。故有白名单，但白名单是
  **逐条登记 + 理由**，不是「一类全放过」。
"""
from __future__ import annotations

import ast
import os
import statistics
import time

import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from lda_harness.smoke_kit import make_check  # noqa: E402

_FALS: list = []
check = make_check(globals(), ok_key="PASS", bad_key="FAIL", indent="",
                   record=_FALS)
T0 = time.time()
AN_ELAPSED_MAX_S = 30.0

_HERE = os.path.dirname(os.path.abspath(__file__))
_ECORE = os.path.join(_HERE, "lda_l2", "ecore")

# ═══════════════════════════════════════════════════════════════════════════
# 阈值与冻结表（**只许收紧**；改动此块必须在提交信息里写明「棘轮收紧」）
# ═══════════════════════════════════════════════════════════════════════════
#: 零入度模块数上限（当前 28；v0.9.367 收紧自 29 —— ddef 已接回 db3_trunk）
ZERO_MAX = 28
#: 入度中位数下限（当前 1.0；规划目标 3.0）—— 只升不降
MEDIAN_MIN = 1.0
#: 入度 ≥3 的模块数下限（当前 28）—— 只升不降
GE3_MIN = 28
#: 模块总数下限（防「目录被抽空 ⇒ 空集永合规」）
MODULES_MIN = 70

#: 🔴 冻结的零入度集合（v0.9.365 快照）。**新增零入度 ⇒ 必红。**
ZERO_ALLOWED = frozenset({
    # 顶层 / 注册表（白名单，见 TOPLEVEL_ALLOW）
    "capability_manifest", "soc_flow",
    # 历史孤岛债务（P1/P2 待接回，见 R3 之外的清单）
    "adc_budget", "analog_mvm", "device_2d", "device_transport", "drealcell",
    "dspread", "drive_scheme", "joint_scale", "layer_stack_ext",
    "layout_feasibility", "scale_basis", "scale_bench",
    "dcnet", "ddroute_grid", "dhdlib", "dinrow", "dmacro", "dpathfinder",
    "dpgrid", "dproc", "dpvt", "dscale", "dwallrr", "dwidth",
    # 本阶段（S1–S4）新增、尚未接回主链的 2 个 —— 见 R3_DEBT
    #   （dliberty 已于 v0.9.366 接回 dsta ⇒ 从本集合与债务表一并移除，棘轮收紧）
    "db3_trunk", "dxcheck",
})

#: 零入度**允许**的顶层项（登记 ≠ 免检：必须真的零入度 + 理由非空 + 双向完备）
TOPLEVEL_ALLOW = {
    "soc_flow": "顶层流程（模拟/存算阵列链：器件→规模→层栈→布局→DRC→LVS→GDS），"
                "没有上游是设计使然",
    "capability_manifest": "能力清单注册表：被门禁与人读，不是计算模块",
}

#: 🔴 R3 冻结债务表：本阶段新增但尚无「非门禁」下游的模块。
#: 契约 = **精确相等**：债务缩小了必须同步删表（强制收口）；债务变大必红。
#: 🔴 空表 = **6/6 全部接回**。空表不是「没事可做」，是棘轮已收紧到零欠债：
#:   任何新模块一出生没消费者，M7 立刻判红（不是「先记债以后还」）。
R3_DEBT = {}

#: 本阶段新增模块（R3 的对象）。必须都真实存在（防拼错 ⇒ 判据空转）。
#: 新模块（R3 检查面）：本阶段新增的 ecore 模块必须在这里 —— 不在 = 逃过「出生即有下游」的检查。
#: v0.9.397（T3）追加 `dprovenance`：它的非门禁下游 = `dsignoff.signoff_ledger`（签核台账）。
NEW_MODULES = ("dliberty", "dlef", "dverilog", "ddef", "db3_trunk", "dxcheck",
               "dprovenance",
               #: v0.9.400（T5/Q4）：非门禁下游 = `dnode.compare(..., with_capacity=True)`（节点视图的单元容量）
               "dnodefit",
               #: v0.9.401（P5）：非门禁下游 = `dsignoff.signoff_ledger`（台账顶层 `cell_layout_coverage`）
               "dcelltpl",
               #: v0.9.402（P2）：非门禁下游 = `dsignoff.signoff_ledger`（台账顶层 `drive_model`）
               "dkdrive",
               #: v0.9.410（F1）：非门禁下游 = `db3_trunk.run_trunk_from_bench`（产品链入口）
               #: 与 `scripts/ecore_capability_audit.py` 的 E14（规模真值证据）
               "dbench",
               #: v0.9.415（F3）：非门禁下游 = `dctrl.build()` 的 `clock` 段（控壳网表 56 DFF）。
               #: 🔴 用 `run_trunk` 不行：1340 门控壳网表在 `place_real` 按纪律拒绝截断，
               #: 那条路径根本跑不到 ⇒ 若接在 `run_trunk` 里就是**假下游**（永不执行）。
               "dcts",
               #: v0.9.420（MEM1）：非门禁下游 = `scripts/build_mem1_material.py`
               #: （对外物料生成器，全文严格门禁）。历史物料脚本因原文案含
               #: 「对标/非流片实测/可复现」不做全文门禁（不改禁语换绿）。
               "memif", "dclaim",
               #: v0.9.422（MEM2）：非门禁下游 = `dsignoff.signoff_ledger`
               #: （顶层 `design_stage_extensions`）；dft 门级结构变换 + dproxy 三族代理核对。
               "dft", "dproxy")


# ═══════════════════════════════════════════════════════════════════════════
# 度量核心（纯函数，便于用「人造图」自证口径）
# ═══════════════════════════════════════════════════════════════════════════
def graph_from_sources(sources: dict) -> dict:
    """`{模块名: 源码}` → `{模块名: set(它依赖的模块)}`（口径见文件头）。"""
    names = set(sources)
    edges = {m: set() for m in names}
    for m, src in sources.items():
        try:
            tree = ast.parse(src)
        except SyntaxError:
            continue
        for n in ast.walk(tree):
            if not isinstance(n, ast.ImportFrom):
                continue
            if n.level >= 1:
                if n.module:
                    base = n.module.split(".")[0]
                    if base in names:
                        edges[m].add(base)
                for a in n.names:                     # from . import x
                    if a.name in names:
                        edges[m].add(a.name)
            elif n.module and n.module.startswith("lda_l2.ecore"):
                parts = n.module.split(".")
                if len(parts) >= 3 and parts[2] in names:
                    edges[m].add(parts[2])
                for a in n.names:
                    if a.name in names:
                        edges[m].add(a.name)
    return edges


def graph_from_dir(dirpath: str) -> dict:
    sources = {}
    for f in sorted(os.listdir(dirpath)):
        if f.endswith(".py") and f != "__init__.py":
            with open(os.path.join(dirpath, f), encoding="utf-8", errors="replace") as fh:
                sources[f[:-3]] = fh.read()
    return graph_from_sources(sources)


# ═══════════════════════════════════════════════════════════════════════════
# R3 的消费者口径：**全仓**（不再只看 ecore 包内部）
# ───────────────────────────────────────────────────────────────────────────
# 🔴 口径缺陷（v0.9.368 修）：R3 的债务理由写着「给一个**非门禁**消费者
#    （webui 只读端点或案例卡 facts）」，但原实现只在 `lda_l2/ecore/*.py` 内部
#    数入度 ⇒ **webui 端点作为消费者根本看不见** ⇒ 这类债务**按定义永远还不掉**。
#    现改为扫 `lda_l2/**.py` + `lda_webui/*.py` + `scripts/*.py`，
#    并排除门禁（`run_*_smoke.py`）与 `__init__.py`（重导出不算「用」）。
#    注意：R1/R2 仍是**包内**复用口径（阈值与冻结快照不动，未放宽）。
_LDA = os.path.dirname(os.path.abspath(__file__))
_REPO = os.path.dirname(_LDA)
SCAN_ROOTS = (
    os.path.join(_LDA, "lda_l2"),
    os.path.join(_LDA, "lda_webui"),
    os.path.join(_REPO, "scripts"),
)


def _is_gate_file(relpath: str) -> bool:
    """门禁文件（`run_*_smoke.py`）**不算消费者** —— 否则「为凑指标造假消费者」。"""
    base = os.path.basename(relpath)
    return base.startswith("run_") and base.endswith("_smoke.py")


def _iter_sources(roots=SCAN_ROOTS):
    """`[(相对仓库根的路径, 源码)]`，已排除门禁与 `__init__.py`。"""
    out = []
    for root in roots:
        if not os.path.isdir(root):
            continue
        for dirpath, _dirnames, filenames in os.walk(root):
            for fn in sorted(filenames):
                if not fn.endswith(".py") or fn == "__init__.py":
                    continue
                p = os.path.join(dirpath, fn)
                if _is_gate_file(p):
                    continue
                try:
                    with open(p, encoding="utf-8", errors="replace") as fh:
                        src = fh.read()
                except OSError:
                    continue
                out.append((os.path.relpath(p, _REPO).replace("\\", "/"), src))
    return out


def _pkg_of(relpath: str) -> list:
    """文件所在包（相对 `lda/`）——用于解析相对 import。"""
    abs_p = os.path.join(_REPO, relpath.replace("/", os.sep))
    rel = os.path.relpath(abs_p, _LDA).replace("\\", "/")
    parts = rel.split("/")[:-1]
    return [] if rel.startswith("..") else parts


def resolved_imports(src: str, pkg) -> set:
    """源码里所有 import 的**绝对模块路径**集合（含 `pkg.mod` 与 `pkg.mod.name` 两种形态）。"""
    out = set()
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return out
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            for a in n.names:
                out.add(a.name)
        elif isinstance(n, ast.ImportFrom):
            # 🔴 level==0 是**绝对**导入 ⇒ 基准必须是空，不能拼文件所在包
            #    （否则 `from lda_l2.ecore import x` 会被解析成 `lda_webui.lda_l2.ecore.x`）
            base = [] if not n.level else list(pkg)
            if n.level and n.level > 1:
                base = base[: len(base) - (n.level - 1)] if len(base) >= n.level - 1 else []
            if n.module:
                base = base + n.module.split(".")
            full = ".".join(base)
            if full:
                out.add(full)
            for a in n.names:
                if full:
                    out.add(full + "." + a.name)
    return out


def repo_consumers(mods, roots=SCAN_ROOTS, exclude=()) -> dict:
    """`{模块: [消费者相对路径...]}` —— 全仓非门禁消费者（排除自身与 `exclude`）。"""
    sources = _iter_sources(roots)
    res = {m: [] for m in mods}
    for rel, src in sources:
        imps = resolved_imports(src, _pkg_of(rel))
        for m in mods:
            if rel in exclude or rel.endswith("/%s.py" % m) or rel == "%s.py" % m:
                continue
            if "lda_l2.ecore." + m in imps:
                res[m].append(rel)
    return {m: sorted(v) for m, v in res.items()}


def r3_missing(consumers, mods=NEW_MODULES) -> list:
    """R3：没有任何全仓消费者的新模块（= 仍欠债）。"""
    return sorted(m for m in mods if not consumers.get(m))


def r3_debt_growth(missing, debt=R3_DEBT, mods=NEW_MODULES) -> list:
    """R3：没有消费者但**不在债务表**的项（债务扩大）。"""
    return sorted(set(missing) - set(debt))


def r3_debt_resolved(missing, debt=R3_DEBT) -> list:
    """R3：债务表里写了但**已经有消费者**的项 —— 该删表却没删（强制收口）。"""
    return sorted(m for m in debt if m not in set(missing))


def indegree(edges: dict) -> dict:
    deg = {m: 0 for m in edges}
    for deps in edges.values():
        for d in deps:
            deg[d] += 1
    return deg


def metrics(deg: dict) -> dict:
    vals = sorted(deg.values())
    n = len(vals) or 1
    zero = sorted(m for m, d in deg.items() if d == 0)
    return {
        "n_modules": len(vals),
        "mean": round(sum(vals) / n, 3),
        "median": float(statistics.median(vals)),
        "ge3": sum(1 for v in vals if v >= 3),
        "ge3_pct": round(100.0 * sum(1 for v in vals if v >= 3) / n, 1),
        "zero": zero,
        "zero_pct": round(100.0 * len(zero) / n, 1),
    }


def zero_violations(zero, allowed=ZERO_ALLOWED) -> list:
    """零入度里**不在冻结集合**的项（新增孤岛）—— 反向探针直接喂变异体。"""
    return sorted(set(zero) - set(allowed))


def main() -> int:
    edges = graph_from_dir(_ECORE)
    deg = indegree(edges)
    M = metrics(deg)

    # ── M0 规模下限（防抽空）─────────────────────────────────────────────
    check("M0 模块数 %d ≥ %d（防目录被抽空 ⇒ 空集永合规）"
          % (M["n_modules"], MODULES_MIN), M["n_modules"] >= MODULES_MIN)

    # ── M1 R1 零入度占比上限 ────────────────────────────────────────────
    check("M1 R1 零入度 %d/%d = %.1f%% ≤ 上限 %d 个（规划目标 ≤12%%）"
          % (len(M["zero"]), M["n_modules"], M["zero_pct"], ZERO_MAX),
          len(M["zero"]) <= ZERO_MAX,
          "超出=%d" % (len(M["zero"]) - ZERO_MAX))

    # ── M2 冻结集合：新增孤岛必红 ───────────────────────────────────────
    v2 = zero_violations(M["zero"])
    check("M2 零入度集合 ⊆ 冻结快照（%d 项）—— 新增孤岛必红" % len(ZERO_ALLOWED),
          not v2, "新增孤岛=%r" % (v2,))

    # ── M3 白名单双向完备：写了必须真的零入度 ───────────────────────────
    not_zero = sorted(m for m in TOPLEVEL_ALLOW if deg.get(m, 0) != 0)
    missing = sorted(m for m in TOPLEVEL_ALLOW if m not in deg)
    check("M3 白名单双向完备：%d 项都真实存在且真的零入度（写了却不零 ⇒ 死条款）"
          % len(TOPLEVEL_ALLOW), not not_zero and not missing,
          "已非零=%r 不存在=%r" % (not_zero, missing))

    # ── M4 白名单理由非空 ───────────────────────────────────────────────
    empty = sorted(m for m, why in TOPLEVEL_ALLOW.items() if not str(why).strip())
    check("M4 白名单每项都有非空理由（登记 ≠ 免检）", not empty, "空理由=%r" % (empty,))

    # ── M5 R2 入度中位数下限 ────────────────────────────────────────────
    check("M5 R2 入度中位 %.1f ≥ 下限 %.1f（规划目标 ≥3.0）"
          % (M["median"], MEDIAN_MIN), M["median"] >= MEDIAN_MIN,
          "低于下限")

    # ── M6 入度 ≥3 的模块数下限 ─────────────────────────────────────────
    check("M6 入度 ≥3 的模块 %d 个（%.1f%%）≥ 下限 %d"
          % (M["ge3"], M["ge3_pct"], GE3_MIN), M["ge3"] >= GE3_MIN)

    # ── R3 的全仓消费者（口径见上方常量注释：**看得见 webui 端点**）─────────
    cons = repo_consumers(NEW_MODULES)
    missing = r3_missing(cons)

    # ── M7 R3 债务未扩大（精确契约）─────────────────────────────────────
    grew = r3_debt_growth(missing)
    check("M7 R3 债务未扩大：新模块「全仓无消费者」集合 ⊆ 冻结债务表（%d 条）"
          % len(R3_DEBT), not grew, "债务扩大=%r" % (grew,))

    # ── M8 R3 债务该删没删 ⇒ 红（强制收口，防「永久欠账」）──────────────
    stale = r3_debt_resolved(missing)
    check("M8 R3 债务表无过期条目（已有消费者却仍在表内 ⇒ 必须删表）",
          not stale, "过期=%r" % (stale,))

    # ── M9 债务条目必须有「到期里程碑 + 理由」───────────────────────────
    bad9 = []
    for m, (due, why) in R3_DEBT.items():
        if not str(due).strip() or not str(why).strip():
            bad9.append(m)
        if m not in deg:
            bad9.append(m + "(不存在)")
    check("M9 债务每项都有到期里程碑 + 理由 + 模块真实存在", not bad9, "问题=%r" % (bad9,))

    # ── M10 度量口径自证（人造图：A→B、A→C ⇒ B/C 入度 1，A 零入度）────
    toy = graph_from_sources({
        "a": "from .b import x\nfrom . import c\n",
        "b": "x = 1\n",
        "c": "y = 2\n",
    })
    tdeg = indegree(toy)
    tm = metrics(tdeg)
    check("M10 度量口径自证：A→B/A→C ⇒ 边 %r · 入度 %r · 零入度 %r"
          % (sorted(toy["a"]), tdeg, tm["zero"]),
          toy["a"] == {"b", "c"} and tdeg == {"a": 0, "b": 1, "c": 1}
          and tm["zero"] == ["a"] and tm["ge3"] == 0)

    # ── M11 反向：边的**指向**变 ⇒ 入度分布必变（有区分度）─────────────
    #   注意：只改「链式」是无效探针 —— A→B→C 与 A→B/A→C 的入度分布相同，
    #   必须改成「两条边指向同一节点」（a→b、c→b）才能拉开分布。
    toy2 = graph_from_sources({
        "a": "from .b import x\n",
        "b": "x = 1\n",
        "c": "from .b import y\n",
    })
    check("M11 反向：两条边改指向同一节点 ⇒ 入度分布必变（判据有区分度）",
          indegree(toy2) != tdeg and indegree(toy2)["b"] == 2,
          "toy2=%r" % (indegree(toy2),))

    # ── M12 反向：新增孤岛 / 债务扩大 ⇒ 检测器必报 ──────────────────────
    probe_zero = zero_violations(M["zero"] + ["__fake_new_island__"])
    probe_debt = r3_debt_growth(missing + ["dliberty"],
                               debt={k: v for k, v in R3_DEBT.items() if k != "dliberty"})
    check("M12 反向：塞一个假孤岛 ⇒ M2 必报 ∧ 从债务表删一条（模块仍无消费者）⇒ M7 必报",
          probe_zero == ["__fake_new_island__"] and probe_debt == ["dliberty"],
          "zero=%r debt=%r" % (probe_zero, probe_debt))

    # ── M13 R3 口径自证：消费者必须**真的扫到 ecore 之外** ───────────────
    #   若判据只在 ecore 内部数，db3_trunk 的真实消费者（lda_webui/digital_case.py）
    #   就永远看不见 ⇒ 那条债务按定义还不掉。这里用「缩根 ⇒ 必判缺」反证口径有效。
    cons_ecore_only = repo_consumers(NEW_MODULES, roots=(os.path.join(_LDA, "lda_l2", "ecore"),))
    miss_ecore_only = r3_missing(cons_ecore_only)
    check("M13 R3 口径自证：扫描根缩回 ecore 内部 ⇒ db3_trunk 必判「无消费者」，"
          "全仓口径下则看得见它的 webui 端点消费者（判据不是恒真）",
          "db3_trunk" in miss_ecore_only and "db3_trunk" not in missing,
          "ecore_only 缺=%r 全仓缺=%r" % (miss_ecore_only, missing))

    # ── M14 反向：门禁文件不得计为消费者（「为凑指标造假消费者」）────────
    gate_like = [p for p in ("lda/run_x_smoke.py", "lda/run_ecore_s6_smoke.py")
                 if _is_gate_file(p)]
    scanned = [rel for rel, _src in _iter_sources()]
    scan_has_gate = any(_is_gate_file(p) for p in scanned)
    check("M14 门禁文件不计为消费者：`run_*_smoke.py` 一律排除（扫到 %d 个源文件，"
          "其中门禁 %d 个）" % (len(scanned), sum(1 for p in scanned if _is_gate_file(p))),
          len(gate_like) == 2 and not scan_has_gate,
          "gate_like=%r scan_has_gate=%s" % (gate_like, scan_has_gate))

    # ── M15 db3_trunk 的消费者必须是**真的代码**（不是重导出/门禁）────────
    c_db3 = cons.get("db3_trunk") or []
    check("M15 db3_trunk 已有非门禁消费者（B3 干线不再只有门禁在调它）",
          any(p.endswith("lda_webui/digital_case.py") for p in c_db3)
          and not any(_is_gate_file(p) for p in c_db3),
          "consumers=%r" % (c_db3,))

    # ── M16 自入 CI core ────────────────────────────────────────────────
    with open(os.path.join(_HERE, "run_ci_regression.py"), encoding="utf-8") as fh:
        ck = fh.read()
    check("M16 本门禁已登记进 CORE_SMOKES（防静默漏接）",
          "run_ecore_reuse_metrics_smoke.py" in ck)

    # ── M14 耗时 ────────────────────────────────────────────────────────
    dt = time.time() - T0
    check("M0t 门禁耗时 %.2f s < %.0f s" % (dt, AN_ELAPSED_MAX_S), dt < AN_ELAPSED_MAX_S)

    print("")
    print("  口径：R1/R2 = 包内（lda_l2/ecore/*.py 的入度）· R3 = 全仓非门禁消费者")
    print("  R1 零入度 %d/%d = %.1f%%（上限 %d · 目标 ≤12%%）"
          % (len(M["zero"]), M["n_modules"], M["zero_pct"], ZERO_MAX))
    print("  R2 入度中位 %.1f · 均值 %.2f · 入度≥3 %d（%.1f%%）（目标中位 ≥3）"
          % (M["median"], M["mean"], M["ge3"], M["ge3_pct"]))
    print("  R3 新模块 %d 个 · 已接回 %d · 债务 %d 条（%s）"
          % (len(NEW_MODULES), len(NEW_MODULES) - len(missing), len(R3_DEBT),
             ", ".join("%s(→%s)" % (k, v[0]) for k, v in sorted(R3_DEBT.items())) or "无"))
    for _m in NEW_MODULES:
        print("      %-10s ← %s" % (_m, ", ".join(cons.get(_m) or ["（无消费者 · 欠债）"])))
    print("")
    if _FALS:
        print("复用度量有红色：%s" % ", ".join(_FALS))
        return 1
    print("复用度量全绿 · 零入度与环境已被冻结上限锁住（只许收紧），债务表每次 CI 打印在脸上")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
