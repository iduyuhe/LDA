"""D-77 · 验证合约工业化 —— 持续集成全量回归统一入口。

把 LDA 全部验证（130 个 run_*smoke*.py + run_harness.py B1-B18+E1-E3）收敛到
**一条命令、一份机器可读报告**——降低社区协作门槛（新贡献者/第三方跑
`python run_ci_regression.py` 即可看全量回归红绿），对齐 D-04 三套裁判统一。

特性：
  - 自动发现 `lda/run_*smoke*.py` + `run_harness.py`（新增 smoke 零配置纳入）；
  - 每项独立子进程（隔离环境，崩溃不影响他者）+ 超时保护 + 输出尾部捕获；
  - **SKIP 语义**：退出非 0 且输出含 SKIP/无 GPU/无 numba 等优雅降级标记
    → 记 SKIP（非 FAIL），区分"环境缺失"与"真失败"；
  - `--tag core`：内置 CI 安全集（纯 numpy 快速，ubuntu CI 可跑）；
    `--tag all`（默认）：全量（重 FDTD / GPU 项本机或 venv 跑）；
  - 输出：JSON 报告（机器可读，供 CI 解析/趋势）+ 人类可读汇总表。

验收（死标量）：FAIL=0（真失败清零）→ 回归绿；SKIP 不计失败但逐条列出原因。
LLM 不进判决路径。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from typing import Any, Dict, List, Optional

_HERE = os.path.dirname(os.path.abspath(__file__))
_LDA_ROOT = _HERE          # 本脚本位于 lda/（包根）

# CI 安全集：纯 numpy 快速 smoke（对齐 .github/workflows/ci.yml 已挑选步骤 +
# D-73~D-76 新增解析模型/标准 smoke）。重 FDTD/GPU 项（sparams/adjoint/
# wdm_coupler 标定等）走 --tag all 在本机/venv 跑。
CORE_SMOKES: List[str] = [
    # 裁判 + 标准题
    "run_harness.py",                        # B1-B13 物理定律锚 + E1-E3 实证锚（21 题）
    "run_benchmark_falsifiability_smoke.py",  # 反自证桩护栏：独立候选数 + 10% 扰动必 FAIL（v0.9.14 P0-1，84→85）
    # 🔴 v0.9.37（T-7）：一键复现入口 quickverify 自身守护——正向环境 OK +
    #   反向（注入 blocked 模拟缺依赖）必须报 missing + 版本核对非空。
    #   秒级（不跑子进程验证，那部分由 quickverify 主模式覆盖）。core 94→95。
    "run_quickverify_smoke.py",
    "run_mcp_smoke.py",                      # L1 协议层（MCP 工具路径，D-104 入 core）
    "run_l1_agent_smoke.py",                 # L1 协议层全链路（KernelGateway + L0 IR + candidate，D-105 入 core）
    "run_l1_spec_smoke.py",                  # P1.1 L1 协议层开放标准零漂移（代码-契约逐字段一致，2026-09-30 入 core）
    "run_agent_loop_smoke.py",               # agent 自迭代设计闭环（DesignAgent「AI for AI」最小实证，D-106 入 core）
    # IR / 谱形 / 环形（纯 numpy）
    "run_ir_d05_smoke.py", "run_ir_ring_smoke.py", "run_ir_spec_smoke.py",
    "run_spectrum_loop_smoke.py", "run_ring_fdtd_smoke.py",
    "run_ring_double_verify_smoke.py",
    # 器件库 / 版图 / DRC / 流水线
    "run_device_fdtd_smoke.py", "run_dc_transmission_smoke.py",
    "run_device_library_smoke.py", "run_gds_smoke.py", "run_drc_smoke.py",
    "run_layout_sim_smoke.py", "run_drc_fix_smoke.py", "run_drc_pdk_smoke.py",
    "run_pipeline_smoke.py", "run_pipeline_multidevice_smoke.py",
    "run_pipeline_realize_smoke.py", "run_primitives_smoke.py",
    "run_gc_smoke.py", "run_coupler_band_smoke.py",
    "run_d06_smoke.py", "run_d10_smoke.py", "run_pdk_smoke.py",
    # Track D / 标准层（D-73~D-76）
    "run_tunable_wdm_smoke.py",     "run_qeda_topology_smoke.py",
    "run_schip_s1_smoke.py",       # 超导征程 S1：单 transmon 单元 DRC/LVS 签核（D-133）
    "run_schip_s2_smoke.py",       # 超导征程 S2：耦合 transmon 对 DRC/LVS + 物理签核（D-134）
    "run_schip_s3_smoke.py",       # 超导征程 S3：N 比特阵列 P&R + 规模 DRC/LVS + 逐边物理（D-135）
    "run_schip_s4_smoke.py",       # 超导征程 S4：读出/控制线路 + 串扰/损耗预算（D-136）
    "run_schip_s5_smoke.py",       # 超导征程 S5：大 N 路由 + 频率避撞 + 规模压力（D-137/142/143）
    "run_soc_s2_smoke.py",         # 光子计算 SoC 征程 S2：集成度判据 C2/C3/C6/C8/C9 机器核验（G2 功能级 EIC / G3 多层光电 GDS / G5 冷态标定对接）
    "run_soc_s3_smoke.py",         # 光子计算 SoC 征程 S3：端到端设计包 + C1-C9 机器核验（真实 N×N 主权 P&R GDS / EIC / 光 IO / 封装光源 / 标定环 / 端到端推理 vs 数字 golden）· CI core 297→298
    "run_soc_s4_smoke.py",         # 光子计算 SoC 征程 S4：规模爬升 G6（N 16→32→64→128）· 复用 S3 全链路 C1-C9 + 规模债照妖镜（n_unresolved_crossings==0 / n_mzi==N(N−1)/2）· CI core 298→299
    "run_soc_s5_smoke.py",         # 光子计算 SoC 征程 S5：主权 GDS 真实导出 + DRC/LVS 全流程签核（N=64 落盘 lda_64x64_mzi_mesh.gds + 文件往返 sha256 无损 + 几何 DRC + 含 M3 奇圈破局层 + 整芯片 SoC GDS 含 M3 + mesh 子集逐层一致）· 复用 C1-C9 · CI core 299→300
    "run_soc_s5_ext_smoke.py",     # 光子计算 SoC 征程 S5-ext：在 S5 之上叠加 G1 单片激光 + G4 foundry PDK 对接（AIM Photonics 公开近似层映射 + foundry DRC 签核 + FP 腔单片激光集成判据）· 复用 S5 全链路 C1-C9 + S5-G1~G5 · CI core 300→301
    "run_soc_g6_tiling_smoke.py",  # 光子计算 SoC 征程 G6 杠杆②：多核 array tiling（M×M 主权核几何复制 + 阵列 DRC/LVS/层栈/MVM/跨核光 IO）· 复用 S5-ext 单核主权 GDS（build_soc_gds）· CI core 301→302
    "run_soc_g6_wdm_tdm_smoke.py",  # 光子计算 SoC 征程 G6 杠杆①③：WDM 多 λ 复用（主权 mesh 波长相关酉真算 + demux/mux GDS DRC）+ 时间复用调度（K 帧 MVM 保真 + 重配置相位变更计数）· 复用 S5 全链路 C1-C9 + S5-G1~G5 · CI core 302→303
    "run_soc_tapeout_signoff_smoke.py",  # 光子计算 SoC 征程 G6 收官：主权 GDS → foundry DRC 闭集 流片 signoff（G4 foundry_pdk + 显式闭集规则牌，13 条闭集规则全过）· 复用 S5 全链路 C1-C9 + S5-G1~G5 拿主权 GDS · CI core 303→304
    "run_soc_tapeout_signoff_deck_smoke.py",  # 光子计算 SoC 征程 G6 收官增量：真实 foundry NDA deck 替换闭集机制（FoundryDeck schema + load_foundry_deck + 模板文件加载替换 + 反向探针证明替换真生效 + env 注入 + 加载器 provenance 护栏）· 复用 S5 全链路 · CI core 304→305
    "run_soc_pdk_integration_smoke.py",  # 光子计算 SoC 征程 S5-ext：真实 foundry PDK 对接机制（多 foundry 公开近似注册表 AIM/Tower/GF/imec + FoundryPDK 契约 schema + load_foundry_pdk + 主权 GDS 符合性校验 + 反向探针证明替换真生效 + 加载器 provenance 护栏）· 复用 S5 全链路 · CI core 305→306
    "run_large_scale_smoke.py",
    # 工业化验证（D-76：FAIL 检出机制 + 性能基准——坏 smoke 残留根治的守卫）
    "run_ci_industrial_smoke.py",
    # 生态共建链（D-93~D-98：harness 扩展 / 提交 / 评审→落地→发布，纯 numpy 快速）
    "run_ecosystem_smoke.py",        # harness B1-B18 + 主权 A/B/C + Registry 自检 + eco_d93 快照同步
    # 🔴 v0.9.359 **对拍隔离（自主可控红线）**：把「外部工具只能当尺子、不能当裁判」
    #   做成机核判据。**不另造黑名单，直接读既有主权注册表 `SOVEREIGN_DEPS`（A/B/C）**——
    #   两份名单必然漂移。三条判据：P1 账本角色（外部工具出现在 golden/source/evidence
    #   判定位 ⇒ 红；出现在 candidate/oracle ⇒ 允许，这正是「独立候选」的正当用法）、
    #   P2 主链零外部 import、P4 对拍脚本不得进 CORE（参考工具缺席时全量必须仍全绿）。
    #   顺带逼出一处真缺口：数字后端要对的四个开源参考（OpenROAD/OpenSTA/Yosys/nextpnr）
    #   在既有 17 条里**一条都没登记** ⇒ 补登记为 B 级（OpenSTA 的 GPL 传染写明「只黑盒」）。
    #   **14 判据**（含 4 条反向探针 + 别名表自洽 + CORE 抽取下界）。净增 0 锚。CI core 391→392。
    "run_xcheck_isolation_smoke.py",
    "run_ecosystem_submit_smoke.py", # 社区提交入口（器件 + 批量 + 提案）
    "run_ecosystem_publish_smoke.py",# 评审→落地→发布 全链（含补丁生成）
    # 实证大数据锚（D-62：harness E1-E3 实证锚题 + 语料评审流，纯 numpy 快速）
    "run_empirical_anchor_smoke.py",
    # 🔴 v0.9.186（WebUI 标准 JSON 出口事故修）：非有限 float（±inf / NaN）一旦以
    #    Python float 跨 HTTP 边界 ⇒ `json.dumps` 产出 `-Infinity`（非标准 JSON）⇒
    #    浏览器 `JSON.parse` 抛 "No number after minus sign" ⇒ 整卡崩；而 Python
    #    `json.load` **接受**该字面 ⇒ 旧验收是**假绿**。本门禁守「前端能不能打开」。
    "run_webui_json_hard_smoke.py",         # 8 张 demo 卡标准 JSON 出口 + oi 真 −∞ tag
    #   + N3 签核 schema（v0.9.283 · 18 张卡 × grade/evidence/deck 三维）
    #   + N3-a 锚登记对拍（S5b 登记≡卡上 · S5c 三档自洽 · S6b 对拍器反向探针）
    # 实证语料库入口（D-66 入 core）：ci.yml 自 v0.9.8 起一直跑它，但**本地 core 未收录**
    # → D-63 引入的相对导入 bug 让 GitHub 主干红了多个版本而本地全绿（典型「宣称全绿、
    # 主干红」）。入 core 后该类缺口由本地门禁兜底。以子路径调用（cwd=lda/）。
    "lda_harness/run_empirical_bank.py",
    # 来源边界合规审计（D-63：语料 A/B/X 溯源分级 + 锚题溯源状态，秒级）
    "run_provenance_audit.py",
    # WebUI 路由层（D-102：全端点静态 + 快路径实跑，秒级）
    "run_webui_api_smoke.py",
    # P1 芯片级补强（链路框架 + 自动布线 + Agent 元编排 + 双 ground 上提，纯 numpy 快速）
    "run_link_m1_smoke.py", "run_link_m2_smoke.py", "run_link_m3_smoke.py",
    "run_link_m4_smoke.py",
    # P1-M4 补强：芯片级设计验收标准（四锚 A-D 死标量）
    "run_chip_acceptance_smoke.py",
    # 器件库主流封口（v0.8.7：MMI/光栅/方向耦合/可调 transmon/读出配对/CZ 门）
    "run_kernel_seal_smoke.py",
    # 仿真级芯片设计闭环演示（任务 256：WDM 收发 + 量子读出链路双案例）
    "run_chip_design_demo.py",
    # 流片级验证管道（门3 接口细化：PDK→DRC→工艺角→实测回流）
    "run_tapeout_smoke.py",
    # 🔴 v0.9.60：流片**全链路收口**——S3.5 寄生 / S3.6 几何 DRC / S3b 性能角 /
    #   S4 LVS 四段「在管道里真跑起来」的端到端证据（旧 tapeout smoke 只覆盖了
    #   S1-S3 参数级 DRC，四段重路径无端到端断言）。15 判据，每条配反向个案，
    #   含 v0.9.33 层次化零元素假绿防回潮。实测 0.23s。CI core 136→137。
    "run_tapeout_fullchain_smoke.py",
    # 计数一致性门禁（v0.8.10：引擎/包/题库/CI 条数 vs README 宣传串机器断言，防计数漂移根治）
    "run_count_consistency_smoke.py",
    # 🔴 v0.9.79（P0-2 固化必查项）：三分类硬编码护栏同步纪律机器守护——动态推导真值后
    #   grep README 当前账本三分类 / ledger smoke docstring / CONTRIBUTING 顶部账本块，凡数字与
    #   真值不符（或缺失）即 FAIL，并带反向篡改测试证明会响。任何加 degraded_ordinal/严格锚的
    #   PR 必须同步这四处硬编码护栏，否则本 smoke 当场拦截。CI core 176→177。
    "run_p0_count_guard_sync_smoke.py",
    # 🔴 v0.9.31（T-6）：requires-python 声明下限 ≥ 代码实际语法下界（PEP 701 跨行
    #   f-string 须 3.12+）。静态扫描 lda/**/*.py 的 JoinedStr 跨行节点，断言声明不谎报。
    #   防「声明可装 3.11 实则 3.12 才跑得起来」的对外硬阻塞。实测 <2s。
    "run_requires_python_smoke.py",
    # 🔴 v0.9.145（P1 死断言常驻扫描）：对 scripts/*_probe.py 做静态活性扫描——凡探针
    #   声明的「突变锚点串」已不在活代码中（重构后 patch 入口失效 ⇒ 仍绿死断言，血案
    #   D-145）、或目标源文件被删，当场判红，强制把探针重定向到更根本入口。纯 AST +
    #   文本子串，不改源码、不起子进程，秒级。CI core 227→228。
    "run_dead_assert_guard_smoke.py",
    # 🔴 v0.9.145（P1 GPU wheel 预置）：对隔离 CUDA venv（lda_cuda_venv/，gitignore
    #   排除）做**软/Advisory**可用性自检——登记「torch>=2.0 且 CUDA build」预期；venv
    #   缺席⇒SKIP（CI 沙箱 R7 缺口合法缺席，不阻断门禁），venv 存在但损坏⇒FAIL（抓出
    #   "预置了却坏掉"）。绝不 import/安装 torch，不污染环境。CI core 228→229。
    "run_cuda_venv_selfcheck_smoke.py",
    # 🔴 v0.9.145（P2.2）：误差列展示 bug 反向测试——B446-B452 等独立候选与黄金
    #   亚 1e-8 真实吻合偏差，旧实现先 round_float(9位)再相减抹成 0，误显示「完全相等」。
    #   修复后误差从原始 golden/candidate 计算、<1e-12 按抖动吸收（守 ⑥）；本 smoke
    #   反向可证伪（1e-8 偏差误差必须非 0、jitter 必被吸收、自证桩恒 0、真变更必变）。
    #   CI core 229→230。
    "run_report_error_display_smoke.py",
    # 基准对照验证闭环报告（v0.8.11c：15 引擎解析锚 rel + 实证语料覆盖矩阵 + ORACLE 状态）
    "run_benchmark_crosscheck_report.py",
    # 芯片级版图导出增强（v0.8.11d：IO 光栅接入 + 版图统计 + 芯片级 DRC 正负例）
    "run_chip_layout_smoke.py",
    # 🔴 v0.9.33（P0-1）：层次化 GDS 导出。重复单元 → cell + AREF（CPO 250k
    #   实测 897,600 元素/97.45MB → 331 元素/36KB，降 99.96%）。判据含
    #   **几何零丢失**（最危险失败模式是压缩时悄悄丢几何，元素数变小反而
    #   更像"成功"）、非规则设计回退 flat 逐字节一致、DRC/LVS 判决不受影响。
    #   反向测试：删一个 cell 几何 ⇒ 判据精确报 74 个缺失。实测 ~10s。
    "run_hier_gds_smoke.py",
    # 🔴 v0.9.32（P0-0）：IO 光栅耦合器几何定位。此前 boundary 分支漏加端口
    #   偏移 ⇒ 光栅齿全堆局部原点（CPO 250k 有 174,080 个齿错位、占元素
    #   19.4%），而体积/元素数断言因器件主体走 path 恒 PASS，缺陷潜伏至今。
    #   判据 A/B/C/D 经反向测试（缺陷态 5/10 亮红）证明会响。实测 <5s。
    "run_io_grating_offset_smoke.py",
    # loss/效率类引擎（v0.8.11e：实证锚 9 条语料全对照 + 物理合理性）
    "run_loss_engine_smoke.py",
    # 系统级锚（Phase 0 · Merge-0：S1 功率预算 + 防自证负例）
    "run_system_budget_smoke.py",
    # 链路损耗感知（Merge-1a：Waveguide/MZI 可选损耗 + 预算报告）
    "run_link_loss_smoke.py",
    # 性能漂移角扫（Merge-1b：⑥审计落地，光子/量子按域角 + 死标量判决）
    "run_corner_performance_smoke.py",
    # 有源双出口（Merge-2a：相移器/调制器设计量+行为黑箱，22 引擎）
    "run_active_device_smoke.py",
    # B28 MZM 调制器半波电压 Vπ 锚（v0.9.1 · 钉子 D1b=A · 双算法互证守卫）
    "run_b28_modulator_vpi_smoke.py",
    # 模型精度分级（Merge-3a：L0/L1/L2 诚实标注 + 升迁机制）
    "run_model_class_smoke.py",
    # 层级 IR（Merge-3b：子系统 flatten 等价性）
    "run_hierarchy_smoke.py",
    # 开发者 CLI 钩子（v0.8.29：lda design/check/report 薄壳三命令）
    "run_cli_smoke.py",
    # gdsfactory 兼容桥 + GDS 主权几何 DRC（v0.8.30：生态互通 + 计数守护固化）
    "run_gdsfactory_bridge_smoke.py",
    # 版图几何级 RC 寄生估算（v0.8.31：设计侧主权闭环收口 S3.5）
    "run_parasitic_rc_smoke.py",
    # 🔴 v0.9.60：几何级 DRC 语义——旧度量把「多边形细分步长」当线宽（Y 分支
    #   0.039µm 假红）、min_width_ok/min_spacing_ok 两个标志恒 True（假绿）、
    #   间距剪枝要求 bbox 重叠致真违规漏检。11 判据含反向。实测 0.18s。
    #   CI core 135→136。
    "run_gds_drc_semantics_smoke.py",
    # BraggMirror GDS 导出收口（v0.9.61）：侧壁调制布拉格光栅波导几何可导
    #   出、几何 DRC 不假红（同层相接连通域豁免）、寄生可跑、诚实边界
    #   （n_eff 来自平面波导求解器 < 体材料 3.48，≠ 器件库一维 TMM 锚）。
    #   反向 A/B：窄波导与近距独立结构必须被抓。CI core 137→138。
    "run_bragg_gds_smoke.py",
    # WebUI 流片签核 / 几何 DRC 端点接线（v0.9.62）：/api/tapeout + /api/geometry_drc
    #   消费 tapeout_pipeline.run_tapeout_pipeline / gds_drc.check_geometry（真实主权内核，
    #   非副本）；正向实跑 GDS 生成→S3.5 寄生/S3.6 几何 DRC，反向极细波导必触发 FAIL。CI core 138→139。
    "run_webui_tapeout_drc_smoke.py",
    # 产品级基准对照库（v0.8.32：实证锚产品级扩展 + B 生态播种，免流片）
    "run_golden_product_smoke.py",
    # 🔴 研发生产系统（M3 · v0.9.41 补登）：解析《2027 产品规划》→ 四赛道生产任务
    #   全跑通（A5/B4/C4/D4）→ 反向验证护栏 → 断言任务全 done + golden 库不破 +
    #   货架全锚定 + 定价无缺口。含 **D-67 能量守恒 / Q-D67 密钥率上界 / P-CPO
    #   间距几何下界** 三道反向测试（注入回归必须命中，否则判护栏失效）。
    #   ⚠️ 血案：本 smoke 自 M3（v0.9.39）建成起一直**未注册进任何 CI 集**，
    #   而设计文档与 memory 均记载「进 CI 防回归」⇒ 生产链路 17 任务长期裸奔，
    #   坏了不响。典型「标签≠行为」（文档说有门禁 ≠ 门禁真在跑）。
    #   今补登为 CORE 常驻，杜绝「写了 smoke 却没接线」的静默缺口。实测 ~30s。
    "run_production_smoke.py",
    # 对照报告飞轮（v0.8.30：多源死标量对照 + 历史归档 + 覆盖度趋势）
    "run_crosscheck_flywheel_smoke.py",
    # Phase 3 统计锚（S7/S8 蒙特卡洛分布 + 收敛性：红线 + 防自证负例）
    "run_statistical_anchor_smoke.py",
    # Phase 4 提案编译器（生成侧：锚前置剪枝 + 即提即验 + 人终审）
    "run_proposal_compiler_smoke.py",
    # T0-1 多目标帕累托排序护栏（权重反转 ⇒ 前沿位移，防常数假绿；0.33s）
    "run_pareto_rank_smoke.py",
    # T0-2 NLP 需求入口护栏（中/英双向语序 + 缺字段回退默认不杜撰 + 反常数假绿）
    "run_nlp_requirement_smoke.py",
    # T0-3 S8 锚接入护栏（合理链路 PASS / 退化 FAIL / 纯WDM N/A / 反向 nf 扰动）
    "run_s8_anchor_smoke.py",
    # T1 紧凑模型 schema + 反向护栏（参数±20%响应必变，防悬空死参数 / 接 B29/B30）
    "run_compact_model_smoke.py",
    # T1-2 SPICE 兼容网表生成器 + Cadence Spectre 适配（参数变→网表变 / 悬空报错 / Spectre 结构异）
    "run_spice_netlist_smoke.py",
    # T1-B 电学/TCAD 数值内核（C 级自主 · v0.9.69+）：1D 漂移-扩散+连续性（热平衡）
    #   自研求解 N(x) 与 Sze 教科书 p-n 结闭式双向标定（判据 D 网格收敛 + 峰值电场误差
    #   ≤10% + 反向 N_D±20% 必变 + T1 输出不作 ORACLE 守卫）。纯 numpy 亚秒级、零 A 级/
    #   DEVSIM import，无权豁免必进 core。CI core 159→160。
    "run_t1b_drift_diffusion_smoke.py",
    # T1-B-W1 DEVSIM 主权镜像冷备门禁（B 级 Apache-2.0）：vendor/devsim_mirror 存在 +
    #   提交锁定 43b41ca(r2.11.0) + LICENSE(Apache-2.0) + subprocess 隔离纪律。闭合 T1-B-W3
    #   收尾「离线构建证据 CI 门禁」缺口。DEVSIM 未安装→跨校验 SKIP 不破 CI。CI core 160→161。
    "run_t1b_devsim_cold_backup_smoke.py",
    # T1-C-W1 B33-APD 探测器带宽 APD 闭式倍增扩展护栏（A 档行为层）：golden=Miller √M
    #   折减闭式 ≒ candidate 阶跃响应数值积分（判据 D n_time 单调收敛）；反向 V_bias↑⇒带宽↓；
    #   红线 V≥V_br 击穿必 raise + APD 带宽<PIN 带宽。纯 math 零依赖、不破三不做/主权/验证纪律。
    #   CI core 161→162。
    "run_b33_apd_smoke.py",
    # T1-C-W3 B31 Si 载流子色散相移锚护栏（A 档有源 #2）：golden=Soref-Bennett 1987
    #   幂律闭式（design_rule_anchor）↔ candidate=Drude 自由电子气（independent_cross_check，
    #   方法学不同源、故意非恒等 → 判据 D 不撞）；ΔN(V) 一维耗尽近似闭式（零漂移-扩散，红线）；
    #   反向 V_R↑⇒|Δφ|↑；耗尽近似失效阈 10¹⁸ cm⁻³ 必 raise；honest_tier=depletion-approx。
    #   纯 math 零依赖、不破三不做/主权/验证纪律。CI core 162→163（净增 1 严格独立锚）。
    "run_b31_soref_bennett_smoke.py",
    # T1-C-W4 B32 EAM-QCSE 吸收边位移锚护栏（A 档有源 #3）：golden=QCSE 二阶微扰
    #   闭式（design_rule_anchor，MQW 锁定）↔ candidate=1D 薛定谔有限差分数值对角化
    #   （independent_cross_check，数值 vs 解析，判据 D 不撞）；V_mod->F=V_mod/d_stack
    #   闭式（零 TCAD）；反向 V↑⇒|ΔE|↑；高场扰动失效/电离上限必 raise；
    #   honest_tier=qcse-closed-form（MQW 外延 foundry T2 消费非求解）。CI core 163→164。
    "run_b32_qcse_smoke.py",
    # 名誉榜台账护栏（结构合法 + 得分一致 + confirmed 缺陷必挂锚，防刷分/自证；0.23s）
    "run_bounty_ledger_smoke.py",
    # T0 LLM 价值实证（LLM 开启后 Pareto 前沿须出现网格外新非支配点，防开了等于没开；0.31s）
    "run_llm_proposer_value_smoke.py",
    # 红队自动化 + 假独立（对抗命题注入 + 红队模型≠生成器模型，防同脑假独立；0.31s）
    "run_redteam_automation_smoke.py",
    # T0 LLM 红队实证（蓝队生成/红队出题闭环：GLM 对抗候选经三层判卷零漏过+多锚覆盖；0.4s）
    "run_redteam_llm_smoke.py",
    # T0 红队自动攻击端点（/api/redteam_probe 周期化：无key降级不联网+趋势落盘可读；有key断言死标量；<1s）
    "run_redteam_probe_smoke.py",
    # T0 红队 cron 告警定级（classify 反向测试会响：漏过>0/hit_rate>0→CRITICAL，error/skipped/弱攻击→WARN，健康→OK；<0.1s）
    "run_redteam_cron_smoke.py",
    # 系统类型注册表（v0.8.33：link/wdm_demux/quantum_fidelity 分发，复用已验证闭环）
    "run_system_types_smoke.py",
    # 创新超市货架（v0.8.34：前瞻预研货架 · 组合已锚定基元 + 公开信号驱动，红线下护栏）
    "run_innovation_market_smoke.py",
    # 第二梯队-1 A* 布线（贪心→全局最优 + 避障 + 无解诚实退化）
    "run_astar_route_smoke.py",
    # B1 批量并行布线（v0.8.44：route_batch 语义一致 + 收益边界 + 诚实拒绝）
    "run_parallel_routing_smoke.py",
    # P1 全量自动布线器重写（v0.9.52：空间索引+局部窗口 A*+增量占位，
    #   根除旧 router O(N^3.57) 增量瓶颈、实测 O(N^2.59)→O(N^1.16)、正确性零回归）
    "run_router_p1_smoke.py",
    # torch/numba 可选依赖反向护栏（v0.9.53：fdtd3d_numba/fdtd3d_torch 模块级 import
    #   改为优雅降级，核心导入链不再硬依赖 torch/numba；屏蔽环境子进程反向验证）
    "run_torch_numba_optional_smoke.py",
    # B5/B7 回退下限反向护栏（v0.9.53：ORACLE 全不可用时回退设计守则锚下限
    #   B5=3.0dB / B7=-40.0dB 须精确持有+诚实标注 design-anchor；ORACLE 在场须绕开下限）
    "run_b5b7_rollback_floor_smoke.py",
    # 第二梯队-2 三件套（多端网 Steiner + 2D 放置 + 有源基元）
    "run_second_tier_smoke.py",
    # LVS 签核（v0.8.24：版图-原理图一致性 · 签核级 · 版图差距 #5 + S9 锚）
    "run_lvs_smoke.py",
    # G4 器件参数几何回提（v0.9.128：版图几何**独立测量** vs IR 声明 ——
    #   LVS 从「连接一致」升到「连接 + 尺寸双一致」，即 D4 口径的那一半）。
    #   反向护栏两例（改波导长度 / 改环半径）+ 合法必过 + **旧口径漏检实证**
    #   （同一篡改版图：不启用回提 ACCEPT / 启用 REJECT ⇒ 判据实质有效）。
    #   实测 0.3s。
    "run_lvs_geom_smoke.py",
    # T1.2 端到端单命令（v0.9.129：M1 从 0 → **1 条命令** ——
    #   `lda build <goal.json>` 一句话目标 → 设计包 → 版图 → GDS + DRC/LVS 签核。
    #   28 判据：①四类产物 ②无参数 rc=2 且**给指引不抛 traceback**（L1 出口判据 ②）
    #   ③失败路径友好 ④桥接表与引擎输出**双向**一致 + ④a **几何敏感度准入门槛**
    #   （改设计值⇒几何必变；不敏感即「没进版图」不得登记）+ ④b 独立测量一致 +
    #   ④c 已知口径分歧机器化登记（两半同时断言）⑤判决同口径（.md≡.json）
    #   ⑥签核含 G4 几何回提（D4 口径）⑦反向 A 不可桥接**整体失败并指名**（不静默丢器件）
    #   ⑧反向 B engine/kind 不一致必报 ⑨诚实边界 + 互斥完备 ⑩红线零 LLM
    #   ⑪文档不再漂移。实测 ~20s（引擎结果缓存 + top_k=1；BraggMirror 闭环含 2D FDTD）。
    #   🔴 本批已做过 6 组定向变异自证（silent_drop / bridge_all / empty_params /
    #   hint_always_ok / doc_drift / notes_strip）⇒ 逐条精确亮红 + 还原字节级一致。
    "run_cli_build_smoke.py",
    # T1.1 设计包 → GDS 贯通（v0.9.130：可交付 D4 第一条 —— UI 一次点击产出
    #   **可下载 .gds + DRC/LVS 签核报告**）。46 判据：①芯片级双闸 ACCEPT +
    #   G4 回提真的跑 + gds.available/bytes>0 ②**报告与 /api/tapeout 同源**
    #   （canonical JSON 与同一入参的 run_tapeout_check 逐字节相等 —— 「不得双口径」）
    #   ③下载 sha256 == 报告登记（从响应 download_url **取回** query 重建，不手写）
    #   + 无状态确定性 + 改 R 必变 + 改 name **不污染几何** + wg 真的进链路
    #   ④engine_kind 桥接与直连版图口径产出**同一份 GDS** ⑤9 条诚实拒绝
    #   （排除项/不可桥接/越界/非数/多器件/空 payload/下载端无 kind/非数/未知 kind）
    #   ⑥honest_notes 5 条关键边界 + **拒绝分支也带边界** + 实测把「直连路径静默
    #   忽略无效键」钉死（防它某天变成静默生效却无人知）⑦红线零 LLM ⑧接线完备
    #   （routes 三表 + 二进制通道 + 失败 400 + index.html 六个接线名 + 前端真的送
    #   engine_kind 口径 + api_smoke 豁免**配了专项断言**）。
    #   实测 <1s（无引擎求解，纯装配+导出）。**故意不入超时覆盖表**（同 T1.2/T1.3 例）。
    "run_design_tapeout_smoke.py",
    # 🔴 v0.9.131（P2「让别人能用」· 指标 M5/M8 · 里程碑 M-2 外部可用）：把
    #   「文档与可用性」钉成机器判据（**这类工作最容易写完就漂移**）。12 组 38 判据：
    #   ① 文档引用的仓库内路径真实存在（血案：README/一页纸写 `examples/cli_check_example.json`
    #      实为 `lda/examples/…` ⇒ 照抄首条命令即失败）② `lda <子命令>` 必须与
    #      argparse 真实子命令一致 + `lda design` 签名是 `<kind> --target <float>`
    #   ③ 解释器口径唯一（无 3.14/3.11 第二口径）+ pyproject 不自相矛盾
    #   ④ 零基础教程存在且步骤 ≤5（M5）+ 步骤连续 + 每步有可复制命令 + 覆盖 `lda build`
    #   ⑤ API 参考与代码同源（重跑生成器零漂移 ⇒ 不许手改）⑥ M8 覆盖率 ≥80% +
    #      每条描述有代码来源（无 none）⑦ 参考 ≡ 路由表**双向**（含 PATCH 与逐后缀通配；
    #      渲染口径直接 import 生成器的 `wildcard_patterns`，不重写第二份）
    #   ⑧ `LDA_*` 环境变量全部有文档 + 数量声明 ⑨ 部署说明现役口径无过期清单
    #      （**豁免「作废说明」段**：那节按作用就要逐字披露旧错词）
    #   ⑩ WebUI 未登录**事前**入口提示（此前只有事后 401）⑪ `lda/**/*.py` **代码字面量**
    #      无作者机器路径 —— 旧 `run_cli_smoke.py` 把作者解释器绝对路径写成默认值，
    #      外部 clone 跑 `--tag core` 直接假红（「别人不能用」的典型硬阻塞）⑫ 生成器零 LLM。
    #   实测 **4.2s**（CLI --help ×5 + 生成器 --check + 文档静态扫描）/ 38 PASS。
    #   **突变探针 13/13 全部会响**（每条判据各造一个真实反例，含「往 lda/ 新建含作者
    #   机器路径的 .py」；还原逐一 sha256 复核）⇒ 判据非恒真。首轮探针还抓出一个**真
    #   判据缺陷**：⑥ 原读 json 的 `counts` 自述块 ⇒ 抹空 30 条描述照样绿，已改为逐条重算。
    #   **故意不入超时覆盖表**（同 T1.1/T1.2/T1.3 例：远低于默认兜底 300s 的项配 300s 行
    #   只制造审计噪声）。
    "run_p2_usability_smoke.py",
    # 🔴 v0.9.132（P3「横向交叉验证网」· 指标 M3 · 自证短板闭合）：469 锚纪律里
    #   **唯一成体系的空白** = 「有多少个「器件 × 物理量」真被两个**方法学独立**的
    #   自研求解器互验过」此前无人能答（现有交叉验证散落在各锚内部、从未集中登记）。
    #   本 smoke 把它机器化：集中登记 + 逐格实测误差 + 每格**判据 D**（精化参数
    #   扫描残差严格单调降、粗端 >1e-13、细端 <tol）。9 格（7 格有判据 D + 2 格
    #   如实登记为 model_limited）+ 3 项**实测否决**候选格留痕。
    #   🔴 本批最重要的实测结论：**「解析 ↔ 数值」的格不一定有判据 D** —— 误差由
    #   数值离散主导才有（Bragg/EME/读出/谐振器/Lindblad/MZM/MMI），由解析式固有
    #   近似主导则扫参数**残差不变**（Transmon Koch、χ Blais）⇒ 后者如实标
    #   model_limited 并附「扫参数不变」实测证据，**不冒充**有判据 D。
    #   另**实测否决**三项：平板 TE 扫 dl 残差不单调、DC coupler 超模↔FDTD 定量
    #   对拍 rel=192%（证伪 docstring 承诺的 40% 从未实装）、Ring FSR 本档位采样
    #   不足以出双峰 —— 没进去的也留痕（防「凑数收录」）。
    #   实测 **14.5s**。**突变探针 9/9 全部会响**（含「把 model_limited 谎报成
    #   convergent」）⇒ 判据非恒真。**故意不入超时覆盖表**（同 T1.1/T1.2/T1.3/P2 例）。
    "run_cross_solver_matrix_smoke.py",
    # 🔴 v0.9.132（P3-T3.3 · 对抗题自动判分 · 迈向 VMM Tier-4）：开放对抗题库
    #   `seed_empirical.json` 的 4 道入库题此前**只被打印**（有题、无判分）。本 smoke
    #   逐题绑定 in-tree 求解器并自动判分，判据全部来自**物理必然性**而非拟合式：
    #   A-TAPER-FAST（有限长度必 T<1 严格 + 渐变不劣于突变结下界）、
    #   A-HETERO-MODE（模场失配必 η<1 严格 + 网格档位无关）。
    #   🔴 诚实交付 **2 道可判分 + 2 道如实标注不可判分**（A-BEND-R2 无弯曲辐射损耗
    #   求解器 / A-CROSS-TIGHT 的 engine_crossing 是唯象式且不读 gap）—— 不虚报 4/4。
    #   每题带反向测试：陷阱答案（如绝热高估 T=1.0）**必不通过**。
    #   disposition 三态完备、**禁静默跳过**（新题未登记 ⇒ 门禁红）。
    #   实测 **0.4s**。**突变探针 3/3 会响**（"把陷阱答案换成正确答案" 必红）。
    #   **故意不入超时覆盖表**（同 T1.1/T1.2/T1.3/P2 例）。
    "run_adversarial_scoring_smoke.py",
    # LVS 短路检测宽相等价护栏（P0-2b · v0.9.36：几何均值 cell 退化根治守卫）
    #   生产 _collect_cross_shorts（线段网格宽相）vs naive O(n²) 双重循环真值
    #   逐字节一致。防「提速改 cell 却悄悄改变短路集合」的静默回归（铁律：
    #   没被验证过的护栏不算护栏）。覆盖单集合/跨层/共享端点/长跨/狭长阵列
    #   含反例。实测 <60s（elongated 800 行 naive 超时会止步 200 行）。
    #   🔴 教训：根级 verify_lvs_cross_equiv.py 曾内嵌旧标量 cell 副本、
    #   根本没测生产代码 ⇒ 护栏必须测真实现，不是「看起来像实现」的副本。
    "run_lvs_cross_equiv_smoke.py",
    # 千器件规模扩展（v0.8.26：版图差距 #7 收官 · S11 规模锚）
    "run_scale_smoke.py",
    # 千器件芯片级演示（v0.8.27：千器件版图接入演示 · GDS/DRC/LVS 双闸）
    "run_chip_scale_demo.py",
    # CPO 共封装光引擎阵列（v0.8.47 · 阶段2：十万级真实器件样例——
    # 层次化器件构成 + 参数由谐振条件反解 + 端口线对齐零跳线几何 + 正反例双验）
    "run_cpo_array_smoke.py",
    # CPO 阵列规模纵深守护（v0.9.2 · 25 万器件实跑 + 近线性预算守卫，防回归 O(n²)）
    "run_cpo_array_scale_smoke.py",
    # 商务闭环（v0.9.0：创新超市商业化链路——注册/下单/凭证/审批/下载限次/
    # 对公申请/定制状态机/我的模块/账号重置/意见收集，函数级快速回归）
    "run_store_flow_smoke.py",
    # ---- 量子侧（QEDA）回归（v0.9.1 · P0-1 · 解除 R1）----
    # 背景：量子占 7/22 引擎、13/47 锚，但此前 9 个量子 smoke 全不在 core 门禁，
    # 导致双引擎的一半无回归保护。实测 9 个全部 PASS，其中 7 个为亚秒级、
    # 2 个含 FDTD 仿真约 180-200s —— 全部纳入，慢的两项配 timeout override。
    "run_ir_quantum_smoke.py",            # L0 IR 量子子集
    "run_quantum_devices_smoke.py",       # 量子器件库
    "run_quantum_design_smoke.py",        # 量子设计闭环
    "run_multiqubit_smoke.py",            # 多比特系统
    "run_multiqubit_fidelity_smoke.py",   # 多比特保真度（D-46/D-47 路径）
    "run_readout_fidelity_smoke.py",      # 读出保真度
    "run_readout_chain_smoke.py",         # 读出链路
    "run_splitter_readout_smoke.py",      # D-63 方向耦合器×量子读出（含 FDTD，~198s）
    "run_splitter_readout_cal_smoke.py",  # D-66 标定版读出（含 FDTD，~179s）
    # ---- 2D 半矢量本征模求解器（v0.9.23 · P0 自证）----
    # E2 由「降级量级参考」升为「严格独立候选」的**凭据守护**：没有它，升级所依据的
    # 「窗口散射 <1e-5」「实证对照 Δ=8.4e-5」两条实测就只是 note 里的散文，
    # 改网格/窗口/ARPACK 参数会静默失效（铁律：没被验证过的护栏不算护栏）。
    # 含 5 次 2D 本征解，实测 ~89s ⇒ 配 timeout override。
    "run_semivec_mode_smoke.py",
    # 🔴 v0.9.26：EME 锥度求解器（B8 候选）自校锚，9 条含 3 条收敛扫描，实测 ~33s。
    #   （注：v0.9.24 曾要求新慢 smoke 入 CORE 时登记
    #   `run_ci_industrial_smoke._SLOW_CORE` 以撑住内部嵌套子回归；v0.9.28 起
    #   industrial 不再嵌套重跑全量 core，该机制已废弃，无需再登记。）
    "run_eme_taper_smoke.py",
    # 🔴 v0.9.27（T-1）：判据 D 常驻护栏（代数恒等 vs 真数值离散化）。
    #   现行行为判据拦不住「数学等价的另一种写法」（实测反例 B28：沿程积分
    #   与闭式均匀段剖分守恒 ⇒ 残差恒 4.44e-16 但扰动同步响应 ⇒ 会被误判
    #   独立候选）。本 smoke 守护 candidate_discretization_responds（定义于
    #   lda_harness/harness.py 单一定义处）+ 全 20 道基线残差普查。实测 ~15s。
    #   （v0.9.24 的「入 CORE 须登记 _SLOW_CORE」铁律已于 v0.9.28 废弃：
    #   industrial 不再嵌套重跑全量 core。）
    "run_d_criterion_smoke.py",
    # 🔴 v0.9.28（T-2）：B28 数值零点拟合候选护栏（判据 D 双对照：nullfit
    #   收敛 vs 沿程积分代数恒等）。实测 ~3s。
    "run_b28_nullfit_smoke.py",
    # ---- Lindblad 门保真度求解器（v0.9.24 · P0 自证）----
    # B10 接线 + golden 语义修正（D-66 第 8 例）的**凭据守护**：没有它，
    # ①「旧式 exp(−t(1/T1+1/(2T2))) 已被证否」②「tol 由 0.01 收紧到 1e-8 后
    # 六路扰动信号仍全部可抓」这两条就只是 note 里的散文，下次有人把 golden
    # 改回旧式、或把 tol 放宽，都会静默失效（铁律：没被验证过的护栏不算护栏）。
    # 纯 4×4 矩阵运算，实测 <3s。
    "run_lindblad_gate_smoke.py",
    # 🔴 v0.9.39（T-9）：B29 热光相移效率 / B30 读出保真度 两道真·可接空白点锚护栏。
    #   各 4 判据（登记防回退 / 正向 PASS / 判据 D 单调收敛+基线>1e-12 / 反向必 FAIL），
    #   镜像 run_b28_nullfit_smoke。实测均 ~3s。CI core 95→97。
    "run_b29_thermal_phase_smoke.py",
    "run_b30_readout_smoke.py",
    # 🔴 v0.9.51（任务②corpus 失真区升格）：E8/E9 实证锚进 52 题集 + 十处定时炸弹动态化。覆盖死角闭合护栏（v0.9.50 任务①）。把 PhaseShifter/readout_fidelity
    #   + 3 复合包的「覆盖闭合」从文档散文变成机器可验证死标量断言（B29/B30 已 strict 且登记宿主、
    #   3 复合包组成严格锚 B14/B4/B22/B26 + S1-S13 + GC-* 覆盖 link/quantum_fidelity、零覆盖集恰为
    #   3 复合包、反向撤 B29 必回落）。~2s，无重依赖。CI core 127→128。
    "run_coverage_deadzone_closure_smoke.py",
    # 🔴 v0.9.41 门禁缺口清零：以下 18 项为审计实测「<1.3s + 纯 numpy（无
    #   torch/numba/cupy/meep/tidy3d）+ 失败会 return 1 的真门禁」，却从未进过
    #   core ⇒ 与 production smoke 同类静默缺口。合计仅 **9.6s**，无理由豁免。
    #   其中含 4 条**锚 smoke**（mzi/qres/fluxonium/transmon_double_verify）——
    #   锚失真是最危险失败模式（v0.9.10 漏算 3.0103dB 在 84 全绿下溜过），
    #   锚不在门禁内 = 失真无警报。core 98→116。
    "run_mzi_anchor_smoke.py",          # MZI FSR × 物理定律锚 B20 死标量比对（unittest 6 断言）
    "run_qres_anchor_smoke.py",         # qubit-resonator 锚（unittest 7 断言）
    "run_fluxonium_anchor_smoke.py",    # fluxonium 锚（unittest 14 断言 · N2 加 H7 双向锁死）
    "run_transmon_double_verify_smoke.py",  # transmon 双路互证
    "run_qeda_depth_smoke.py",          # QEDA 纵深三件套（含负例）
    "run_qubit_resonator_smoke.py",     # qubit-resonator 求解器（含色散区失效负例）
    "run_mixed_system_smoke.py",        # 光-量混合巨型系统（2 正例 + 3 负例）
    # 🔴 M3 量子芯片征程（吃狗粮 · 2026-09-29）· 量子光子硬件层门禁：
    #   D-113 `loqc_states`（量子态层：Fock/HOM/符合计数/玻色采样永久式）+
    #   D-114 `photon_sources`（单光子源：HBT g²(0)/TMSS 预告纯度闭式）+ 
    #   D-115 `detectors`（SNSPD：on-off POVM/PNR 二项/死时间/效率≡损耗桥）+
    #   D-116 `open_system`（多模 Lindblad：Kraus/ODE/张量收缩三法互证）。
    #   纯 numpy · C 级自主 · 零量子 SDK（红线判据内判）；实测 0.10s / 2.20s，
    #   远低于默认预算 ⇒ 无需 `_BUILTIN_TIMEOUT_OVERRIDE`，不动预算基线。
    #   突变探针 `scripts/d113_loqc_probe.py` / `scripts/d114_d116_probe.py` 反证其会响。
    #   账本 470 不变（量子芯片为平台能力演示，未走加锚四件套）。CI core 209→211。
    #   D-117 `calibration`（L3 标定闭环 G_Q5：三点相移/探测器反馈闭环/CRB）+
    #   D-118 `quantum_drc_lvs`（量子 DRC 九规则 G_Q7 + 酉层版图-原理图 LVS 签核；
    #   ⑤损耗预算 D-124 起判**两口径**：总级联 + 每模）+
    #   D-119 `quantum_benchmark`（玻色采样/HOM/过程保真度/综合对标分 G_Q8）。
    #   突变探针 `scripts/d117_d119_probe.py` 反证其会响。CI core 211→212。
    "run_loqc_states_smoke.py",         # D-113 量子态层（14 判据）
    "run_photon_hardware_smoke.py",     # D-114/115/116 光子硬件层（26 判据）
    "run_quantum_calib_bench_smoke.py", # D-117/118/119 标定/签核/基准（26 判据）
    # 🔴 M4 规模对标（吃狗粮 · 2026-09-29）· D-120 `scale_bench`：
    #   闭式规模律（n_mzi=N(N−1)/2 · 深度 N−1 · 单路径插损 (N−1)·per_mzi ·
    #   输出空间 C(N+k−1,k)）+ N=216 实测剖析 + 标定「尺度盲」律
    #   1−F≈(σ/2)√((N−1)/N) + 损耗墙/复杂度墙/架构权衡 + Borealis 216 模对标。
    #   纯 numpy · C 级自主 · 零量子 SDK；实测 N=216 建 mesh 仅 ~0.11s ⇒ 无需预算覆盖。
    #   突变探针 `scripts/d120_scale_probe.py` 反证其会响。CI core 212→213。
    "run_quantum_scale_bench_smoke.py", # D-120 规模对标（27 判据）
    # 🔴 M4 延伸（量子征程 · 2026-09-29）· D-121 `temporal_mesh`：
    #   把 M4 的口号「真路线是时间复用」做成**可构造 + 可判死**的结论 ——
    #   ①构造性通用性：**1 片物理 MZI** 的时间表重建任意 N 模酉到机器精度（N=4…128）；
    #   ②通用性深度下界（参数计数）⌈N(N−1)/2 / ⌊N/2⌋⌉（N 偶⇒N−1、N 奇⇒N，216⇒215）；
    #   ③★修正 M4 口号★：即便取该最优深度，时间复用每模损耗仍**严格高于**静态网格
    #     ⇒ 时间复用买的是**元件数 O(N²)→O(1)**，**不买**深度/损耗；
    #   ④Borealis 浅晶格（3 环）可及参数 ≪ N² ⇒ 维度计数判非通用（放弃通用性换浅深度）。
    #   纯 numpy · C 级自主 · 零量子 SDK；建表与重建均亚秒级 ⇒ 无需预算覆盖。
    #   突变探针 `scripts/d121_temporal_probe.py` 反证其会响。CI core 213→214。
    # 🔴 F-5 根治（v0.9.283 N4）：判据数改由 W9 机器守 ⇒ 说明必须移到**上方注释块**
    #   （`_declared_judge_counts` 只读条目上方注释块，行尾注释解析不到 = 判"缺声明"）。
    #   D-121 时间复用可编程酉 · 实跑 **30 判据**（原行尾注释写 24，跨四版漂移 6 条）
    "run_temporal_mesh_smoke.py",
    # 🔴 M5（量子征程 · 2026-09-29）· D-122 `rect_mesh`：**坐实「紧界 N 可达」** ——
    #   回答 D-121 留下的唯一悬问（参数界 N−1 已证不可达，那**紧界 N** 可达吗？）：
    #   ①★约定桥★ `_ref_T(θ,φ) ≡ mzi_unit_cell(2θ,0)·diag(e^{iφ},1)`（无标量）
    #     `≡ e^{iφ}·mzi_unit_cell(2θ,−φ)`（含标量）——两式**块级精确**。
    #     陷阱：裸 `mzi_unit_cell(2θ,−φ)` 在 2×2 只差标量（看似可忽略），但**嵌入 N×N 后**
    #     该标量只落在本门 2 模 ⇒ 每门注入逐模相位（与邻门不对易）⇒ 网格 ≠ U
    #     （**连全局相位都不是**）：相位不变 fid≈0.005、项目口径≈0.66。
    #   ②★紧界可达★ 换**矩形（Clements）网格**，层数 = 光学深度 = 紧界 **N**（每层真匹配）
    #     ⇒ 紧界 N **可达**（N≥3）；三角 Reck 最优 2N−3 并非最优（N=216：429→216，省 213）。
    #   ③元件数不变：矩形仍用 N(N−1)/2 片门 ⇒ 收益纯在深度；深度仍 Ω(N)
    #     ⇒ D-121「通用与省损不可兼得」**不变**。
    #   复用主权 `lda_layout.mesh_pnr`（fid=1.0 至 N=512），不重造分解；纯 numpy · C 级自主。
    #   突变探针 `scripts/d122_rect_probe.py` 反证其会响（9 条突变各必红）。CI core 214→215。
    "run_rect_mesh_smoke.py",           # D-122 矩形 Clements 网格 · 紧界 N 可达（26 判据）
    # D-123 真实损耗预算（M5 延伸）：把「每模光学深度」接进 dB 账。
    #   ★口径分离★ D-120 `n_stages=N−1` 是**列/阶段数**（对 `reck_decompose` 抽象网格恰=每模深度）；
    #     但平台**邻耦合三角网格**（M1/M2 实测 0 交叉）的每模深度构造实测 = **2N−3**
    #     （同一列内相邻对共享模 ⇒ 是链非匹配）⇒ 列口径低估约 2×（N=216：516 vs 真账 1029.6 dB）。
    #   ★M5 收益兑现★ 矩形每模深度 max=**N**（min=⌊N/2⌋）⇒ N=216 三角 1029.6 → 矩形 518.4 dB
    #     （省 511.2）；元件数不变（同为 N(N−1)/2）。
    #   ★时间复用★ 通用（矩形调度 N）561.6 dB：优于三角静态、贵于矩形静态 43.2 dB（=N·延迟）
    #     ⇒ D-121 结论 3 在**可达基线 N**（非不可达 N−1）上成立；仅浅电路 D=32 ⇒ 83.2 dB 越墙但非通用。
    #   ★下界≠可达★ 浅电路 D=N−1：参数口径够(23220)但紧界未达 ⇒ 不通用（复用 D-121 紧界）。
    #   复用 D-120(per_mzi=2.4)/D-121(0.2,2.6)/D-122(矩形层)，不另建常数；纯 numpy · C 级自主。
    #   突变探针 `scripts/d123_loss_probe.py` 反证其会响（10 条突变各必红）。CI core 215→216。
    "run_loss_budget_smoke.py",         # D-123 真实损耗预算 · 每模深度接进 dB 账（27 判据）
    # D-124 把「每模口径」接进 D-118 签核的 QDR-LOSS-BUDGET（重判更严）。
    #   ★两口径★ 规则 ⑤ 现判**总级联口径**（n_mzi·per_mzi (+交叉)，限 max_loss_db=25）与
    #     **每模口径**（光子实际穿越深度 × per_mzi，限 max_loss_per_mode_db=15）——
    #     每模深度**由提交的 ops 直接数出**（mesh-agnostic：三角 2N−3 / 矩形 N），
    #     与「门总片数 N(N−1)/2」是两个口径（N=8：13 vs 28）。
    #   ★重判更严★ N=5（三角）在总口径下合法（24 dB ≤ 25）但每模口径拒绝（7×2.4=16.8 > 15）
    #     ⇒ 同一设计由「通过」翻为「拒绝」；N=4 两口径皆合法（14.4/12）⇒ 既有参考设计不误伤。
    #   ★矩形收益★ 同预算 15 dB：矩形可签 N≤6 · 三角仅 N≤4（呼应 M5/D-123）。
    #   规则名 / QDR_RULES / n_rules 全不变（仍 `QDR-LOSS-BUDGET` · 9 条）⇒ 既有调用零破坏。
    #   突变探针 `scripts/d124_drc_loss_probe.py` 反证其会响（9 条突变各必红）。CI core 216→217。
    "run_drc_loss_per_mode_smoke.py",   # D-124 DRC 损耗每模口径 · QDR-LOSS-BUDGET 两口径（25 判据）
    # D-125 平台级损耗口径：每模口径推到 lda_l2 + scale_bench 口径订正。
    #   ★平台单一真源★ `mzi_mesh_matmul.mesh_per_mode_optical_depth`（三角 2N−3 / 矩形 N /
    #     抽象 N−1）—— 量子 DRC(D-124) / 规模律(D-120) / 本门禁**四处同值**（防口径漂移）。
    #   ★经典 DRC 损耗通道★ `drc.drc_check_mesh_loss` 判双口径（每模 15 dB + 总级联 25 dB，
    #     与量子 DRC `QDR-LOSS-BUDGET` 同限值、同迁移：N=5 每模 16.8>15 拒 / 总 24≤25 过）。
    #   ★lvs_geom 回提损耗★ `recovered_passive_loss`：回提几何 → 传播 + 环形弯曲（**下界**；
    #     登记的长度参数必须真可回提，由门禁机器复核）。
    #   ★scale_bench 口径订正★ `mesh_scaling_laws` 增 mzi_per_mode=2N−3 / loss_per_mode_db
    #     （N=216：每模 1029.6 vs 列 516.0）；旧键语义**不变**（兼容）⇒ 既有门禁零破坏。
    #   突变探针 `scripts/d125_platform_loss_probe.py` 反证其会响（10 条突变各必红）。CI core 217→218。
    "run_platform_loss_basis_smoke.py",  # D-125 平台级损耗口径 · 三口径一体登记（28 判据）
    # D-126 把「每模口径」继续推到**物理/版图层**：三条损耗通道统一到同一规范词汇。
    #   ★统一登记★ `lda_l2.il_basis`（规范键 7 + basis 四标签 + 序护栏 + 跨通道 manifest）——
    #     本模块**不做物理计算**（物理量唯一实现仍在各通道内，D-125 纪律）。
    #   · `loss_aware_compile.il_per_port_direct_bus` 增 `il_basis_per_mode`（此前只报 mean+var
    #     ⇒ 最坏模藏在方差里）；
    #   · `mesh_tiling` 增 deg 分布（grid2d 实测 deg_min=N/2、deg_max=N、⟨deg⟩=N−1）
    #     与每模式天花板（`IL_total_per_mode_db` / `ceiling_per_mode_*`，用 deg_max ⇒ **更严**）；
    #   · `optical_pareto.optical_metrics` 损耗轴（deg_max，已是每模最坏）登记 `il_basis_per_mode`。
    #   旧键**一字未改**（兼容）⇒ 12 道相关门禁（drc×4 / lvs×3 / lvs_geom / scale_bench /
    #     temporal / calib_bench / D-123 / D-124）零破坏；两条跨模块对账：
    #     ① 总线每抽头 − 瓦片每抽头 ≡ α_prop·(rail_pitch−gap)/1e4（绕行项）；
    #     ② N_tile=4 时 `IL_full`（含 1.3 余量）**仍低于**每模最坏 `IL_max` ⇒ 1.3 是均值上的余量。
    #   突变探针 `scripts/d126_il_basis_probe.py` 反证其会响（12 条突变各必红）。CI core 218→219。
    "run_il_basis_platform_smoke.py",    # D-126 每模口径平台统一登记 · 三通道对齐（32 判据）
    # D-127 「非通用但浅」的可编程子流形设计：把 D-121 的「可编程性前沿 = 参数计数 ⌊N/2⌋·D」
    #   升级为**机器实测的可及自由度 = 可达子流形维数**（雅可比秩，中心差分 + SVD）。
    #   · 上界 `dim ≤ min(2g + N, N²)`（平台静态网格口径：每门 2 参数 + 末端相移屏 N）；
    #   · 🔴 **参数计数会骗人**：全最大匹配（O-only）门数线性增而 dim **恒为 2N**
    #     （块对角 ⇒ 可达集 = (U(2))^{N/2}）= D-121 §2b 阻塞的**定量版**；
    #   · ★**最优浅电路 = 交替砖墙**（O,E,O,E…）★：dim 逐点达到上界；
    #     N=4 全匹配序列穷举（无更优）+ N≤8 beam search + O-heavy 对照 + 随机基线 四重反证；
    #   · ★**通用前沿 D\* = N**★（dim = N²）—— 与 **D-122 矩形网格深度 N**、
    #     **D-121 相邻耦合紧界 N** 三方一致；`D = N−1` 时 dim < N² ⇒ 坐实参数界 N−1 不可达；
    #   · ★跨模块★ `rect_mesh.rectangular_mesh_layers`（平台主权 Clements 分解）的层数 ≡ N、
    #     逐层均为匹配、层尺寸序 ≡ 砖墙 `[N/2, N/2−1, …]`，且其匹配图案喂入实测秩 ⇒ dim = N²
    #     ⇒ **平台自己的 P&R 就是最优砖墙**（门禁 E1–E4）。
    #   突变探针 `scripts/d127_submanifold_probe.py` 反证其会响（12 条突变各必红）。CI core 219→220。
    "run_submanifold_smoke.py",          # D-127 可编程子流形 · 可及自由度 = 雅可比秩（32 判据）
    # D-131 WebUI 光量子计算芯片案例卡（A 档接入）：把「量子征程」九步成果以**只读案例**
    #   呈现（新增 GET /api/qchip_demo + 1 个面板）。门禁核心是**跨源一致性** ——
    #   面板现算值逐项对回已提交的 report JSON（lda_q5 / lda_q5b）与平台常量
    #   （lda_qeda.loss_budget per_mzi/per_step）与平台 rect_mesh 层数，防文案与工程漂移；
    #   另加红线断言（verdict 恒 DESIGN_BUDGET 非 PASS/ACCEPT、LLM 不进判决、免登录不进
    #   HEAVY_POST_PATHS、零重计算=不 import 求解器）。
    #   突变探针 `scripts/d131_qchip_case_probe.py` 反证其会响（10 条突变各必红）。CI core 220→221。
    # 🔴 D-131 光量子芯片案例卡 · 跨源一致 + 红线 · 实跑 **30 判据**
    #   （原行尾注释写 24，跨四版漂移 6 条；F-5 根治后由 W9 机器守）
    "run_qchip_case_smoke.py",
    "run_ir_solve_smoke.py",            # L0/L3 直接消费 IR 真值计算
    "run_wdm_coupler_smoke.py",         # ⚠️ 文件头旧注称其「重」→ 实测 0.30s，属过时排除
    "run_wdm_coupler_wl_smoke.py",
    "run_wdm_coupler_grid_smoke.py",
    "run_wdm_depth_smoke.py",
    "run_wdm_system_smoke.py",
    "run_api_v1_smoke.py",              # v1 API：租户隔离 / 认证 / 插件安全 / license
    "run_data_layer_smoke.py",          # 多用户数据层：隔离 / API Key / 用量计量
    "run_ecosystem_review_smoke.py",    # 生态共建社区评审流
    "run_ecosystem_review2_smoke.py",
    "run_ecosystem_review3_smoke.py",
    # 门禁覆盖门禁（自食其规则：它自己也在 core 集内，见下方 NON_CORE_SMOKES 注）
    "run_ci_coverage_gate_smoke.py",
    # 失败状态分类门禁（守护 _FAIL_STATUSES 记账：漏登记 = 红灯变绿 = 静默假绿）
    "run_ci_crash_classify_smoke.py",
    # 创新超市分类体系护栏（v0.9.42：标签漏标 / 派生表漂移 / 前端回潮 / facets 计数失真）
    "run_shelf_taxonomy_smoke.py",
    # 上架日期护栏（v0.9.43 · N-1：与 git 历史复算比对，防伪造新鲜度 / 前端漏接）
    "run_shelf_listing_smoke.py",
    # 超市前端登录门禁护栏（v0.9.43 D-78：防「已登录却被要求二次登录」回潮 ——
    #   P2-5 改 HttpOnly Cookie 时废用 store_token 却漏改 4 处门禁的同类改造留半截）
    "run_store_auth_gate_smoke.py",
    # 豁免表理由防腐化护栏（v0.9.46 N-2：理由必须含真实实测耗时，
    #   禁「超时」式搪塞 —— N-2 复测抓到两条旧注「>60s 超时」实为 47.2s/64.3s 完成）
    "run_noncore_reason_smoke.py",
    # stats.html 数据看板接线护栏（v0.9.47：路由白名单 + HttpOnly Cookie 探活显示，
    #   取代可被 XSS 伪造的 localStorage 影子标志；含真跑 + 反向测试）
    "run_stats_nav_wiring_smoke.py",
    # 智能体客服「选择后能真正回复」护栏（v0.9.47：根因 = cs_widget.js addMsg 漏写
    #   return m 致 wait=undefined、removeChild 抛错、回复永远卡「…」；含真跑往返 +
    #   addMsg 必须 return m 静态守卫 + 反向污染测试）
    "run_cs_agent_chat_smoke.py",
    # 管理员令牌 fail-closed 护栏（v0.9.48 N-3：_admin_token() 移除硬编码默认串，
    #   未设 LDA_ADMIN_TOKEN 即返回空串 fail-closed，杜绝漏设环境变量即用公开弱令牌
    #   登录的 fail-open 漏洞；含源码静态查 + 子进程行为 + 起服务登录真跑 + 反向）
    "run_admin_token_smoke.py",
    # 🔴 v0.9.6x 权限审计 2026-09-09：重计算 POST 登录闸门完备性护栏（P2.5）。
    #   防「重计算须登录」纪律回潮：凡 handler 直调 _app.run_* 的 POST 端点必须
    #   ∈ HEAVY_POST_PATHS。审计时 grep 全部 smoke 无任何判据守护该集合——
    #   正是设计启发扫出第 7 个漏网点 /api/verify（跑全 48 锚判决回路）。
    #   纯静态 ast 扫描 <1s；C4 反向剔除 agent_loop/verify 必须 FAIL。
    "run_heavy_post_gate_smoke.py",
    # 🔴 v0.9.6x 权限审计 2026-09-09：公开写端点 IP 限流护栏（P3）。
    #   获客/生态投稿端点（opinion/purchase/ecosystem.submit、store/guide）
    #   故意无鉴权但审计实测匿名 20~30 连打全 200 → store.public_write_guard
    #   10 次/10 分钟 + 端到端转发验证（10×200+第11×429+换IP恢复）。
    #   store.STORE_PATH 先隔离到临时目录再 import，全程不碰 dev 库。
    "run_public_write_limit_smoke.py",
    # 三分类对外一致性护栏（v0.9.48 N-4：README 账本 ≡ 本机 harness 推导 ≡
    #   /api/verification_ledger 端点三分类，任一漂移即红；含反向篡改测试）
    "run_three_class_consistency_smoke.py",
    # 导购二期护栏（v0.9.49 N-5：无 LLM 可降级版；自然语言 → /api/store/guide 对 75 货架
    #   实跑匹配；数字必来自货架数据（price_cny/specs），严禁模板/LLM 杜撰规格数字；
    #   含真跑往返 + 价格真实性核对 + 乱码/空文本优雅返回 + 别名污染失准反向）
    "run_store_guide_smoke.py",
    # L0 IR 逆设计扩面护栏（v0.9.55 ①：IR → D-38 声明式注册表四类已验证器件
    #   闭环 RingResonator/BraggMirror/RingAddDrop/Transmon。含真跑 accepted +
    #   真实 final_params、Bragg 方法一致性<0.1（C 级自主）、反向①未知 kind→
    #   NotImplementedError、反向②篡改注册表删 kind→闭环不通过（路由到真注册表非副本）。
    #   实测 ~20s（Bragg 3D FDTD 终验）。CI core 131→132。
    "run_ir_inverse_design_smoke.py",
    # 🔴 v0.9.57 ②：2D TEz FDTD 求解核 smoke（E5 的**第二条独立求解路线**）。
    #   与 run_mmi_eme_smoke.py 的 EME 路线方法学独立（时域全场 Yee 步进 vs
    #   代数本征模展开），核心判据是**两法在同一离散结构上的对账 |Δ|<0.15 dB**。
    #   同时修正 v0.9.56 的错误结论：那条"2D FDTD 直波导控制实验失败"是**我的
    #   实现缺陷**（scipy eig_banded 对称三对角存储应为 (2,N) 误用 (3,N) ⇒
    #   n_eff 解成 16.18；且入射监测面落在初始波包内部 ⇒ 27% 能量不穿过该面），
    #   不是 FDTD 方法之病。修掉后直波导 10 µm 上 −0.00001 dB。
    #   实测 ~145s（主跑 dl=0.05/t_max=1200 约 62s + 判据 D 两次 dl=0.06 约 78s
    #   + C1 控制实验约 3s + 解析色散预算瞬时）。
    #   CI core 133→134。
    "run_fdtd2d_mmi_smoke.py",
    # 🔴 v0.9.56 ②：MMI 1×2 EME 求解核 smoke（**负结果结论锁**）。
    #   E5（golden 0.05 dB / tol 0.1 dB）两条独立路线探测均实测不合格
    #   （2D FDTD 直波导控制失败；2D-EIM EME 自成像保真度 0.875 + 对 L_π
    #   病态敏感 ±1%⇒2×tol）。本 smoke 11 判据把「求解核是对的」与
    #   「E5 目前确实判不了」**同时钉死**：后者是已知缺口锁，模型够格时
    #   **转红**提醒更新账本。纯 numpy，实测 ~17s。CI core 132→133。
    "run_mmi_eme_smoke.py",
    # 🔴 v0.9.59 治理⑤收尾：可选后端（torch/numba/cupy）模块级硬依赖**全包**护栏。
    #   ① 静态：ast 扫描 lda/ 全包（393 文件）在模块级（非 try / 非函数类体内）
    #      不得裸 import torch/numba/cupy —— 范围是全包而非硬编码清单，新增文件
    #      自动纳入，杜绝「清单会增长 ⇒ 断言静默漂移」的定时炸弹（v0.9.41 铁律）。
    #   ② 动态：屏蔽 torch/numba/cupy 的子进程里 runpy 实跑 4 个顶层 GPU 脚本
    #      （activate_gpu_fdtd3d / run_fdtd3d_torch_selfcheck / run_large_grid /
    #      verify_gpu_focused），断言「打印指引后退出码 2」而非 ImportError 裸崩。
    #   ③ 反向测试 R1（扫描器双向标定：坏样本必被抓 / 好样本必放行）+ R2（顶层
    #      裸 import 的坏脚本必须裸崩，证明步骤②真能区分优雅降级与硬依赖）。
    #   CI core 134→135。
    "run_optional_import_guard_smoke.py",
    # 🔴 v0.9.62：验证成熟度模型（VMM）底线护栏——守护三分类 26/1/25 不被越级谎报 +
    #   provenance 完整性（每锚 maturity_tier/provenance/upgrade_path 齐备 + Tier-1 必含
    #   upgrade_path）+ 低置信「self_authored_closed_form」锚显式可见（19 道，防 B16 型
    #   安静翻车：因子 3 错 33% 混在自证桩里无人盯）。纯分类循环（52 锚），实测 0.42s，
    #   亚秒级无重依赖，按准入准则无权豁免，必须进 core。⚠️ 防止「写了护栏却没进 CI」血案：
    #   本 smoke 建成时漏登 CORE_SMOKES（与上轮 B16 假绿同属「标签≠行为」纪律缺口），
    #   今补登常驻。CI core 152→153。
    "run_maturity_baseline_smoke.py",
    # 红队锚面 fuzz（C · v0.9.62）：攻击面自 S 系列预算锚起步，随账本扩基到 **全部 448
    #   严独锚**（strict_coverage 1.0）。规则式参数扰动（±30%）+ 可选 LLM 增强（env 门控，
    #   复用 RedTeamProposer 同款 HTTP 模式，LLM 只出题不判卷），统一死标量执行器
    #   run_verification 判卷。硬门禁 = 严独覆盖 448/448（攻击面必须全覆盖）；发散点作待
    #   BOUNTY 人工复核情报（落盘 redteam_anchor_fuzz_defects_pending.json），不硬判 FAIL
    #   （防误报哭狼）。⚠️ 本条曾写「实测 ~94s / 亚 300s 默认超时，无权豁免」——那是 52 锚
    #   时代的旧值，随扩基早已失效（差 14.7×）：**现实测 1385.0s**（448 锚 · baseline 12
    #   轮跨轮上界 / censored 2）⇒ 已远超默认 300s，故在 `_BUILTIN_TIMEOUT_OVERRIDE` 单列
    #   **4200s（≈3.03×）**。其「必须进 core」的理由不变（核心攻击面硬门禁）。⚠️ 该注释
    #   过时值曾误导超时预算判断，改动耗时口径时须同步订正此块。CI core 153→154。
    "run_redteam_anchor_fuzz_smoke.py",
    # 验证账本(VMM) 端点 + 前端接线（C · v0.9.64）：GET /api/verification_ledger 的 vmm 块
    #   由生产代码动态推导，与 README 文档账本(26/1/25·低置信 15·provenance 6 类)交叉核对；
    #   并校验 public.html 已接线到该端点（删接线必 FAIL，守「标签≠行为」）。纯 numpy、
    #   秒级、无重依赖，无权豁免，必须进 core。CI core 154→155。
    "run_webui_verification_ledger_smoke.py",
    # 红队 fuzz 发散点裁决（C · v0.9.64）：对 18 处 pending 发散点死标量重判，分类为
    #   预期极值分叉(±30% 有效域外·非缺陷) / 域内疑点(升级 BOUNTY 复核)，把「可证伪」做成
    #   活体信任墙。仅消费 fuzz 落盘、秒级、纯 numpy，无权豁免，必须进 core。CI core 155→156。
    "run_redteam_adjudication_smoke.py",
    # 可封装性链（T3 设计侧虚拟制造 2.0 · v0.9.65+）：耦合容差/对准预算/封装良率，
    #   公开高斯重叠 + Rayleigh CDF（复用 S13 闭式族），含反向测试(σ_align↑→良率↓、
    #   MFD↑→良率↑、可复现、解析↔MC 互证、P-CPO 间距合规不假绿)。provenance 标
    #   self_authored_with_check，σ_align/MFD 为公开假设值、待 T2 实测回填。CI core 156→157。
    "run_packaging_tolerance_smoke.py",
    # v0.9.68（P1①）：B11 环形谐振器 drop 端口谱形匹配 独立候选护栏（ring_fsr_peakfit_b11）。
    # 数值扫 add-drop 环 drop 口传递函数、峰周期拟合 FSR、再算 |FSR-target|/target 与 golden
    # 同一标量（B4 同族谱拟合族，方法学独立）。四判据 + 纯 numpy 亚秒级，无权豁免必进 core。
    # CI core 157->158。
    "run_b11_fsr_peakfit_smoke.py",
    # v0.9.69（P0 沙箱隔离护栏正式注册进 core）：solver_writer 候选代码执行已从「伪沙箱」
    #  升级为「真沙箱」的事实固化进 CI 门禁。四判据：①隔离等级可报告（Linux→strong /
    #  Windows→weak）②weak 红线（allow_weak_isolation 不为真即拒构造）/ strong 默认可构造
    #  ③轻量闭环 v0 FAIL→v1 PASS（沙箱不改变判卷语义）④strong 真隔离（仅 Linux）：降权
    #  nobody 读 /etc/shadow 被拒 + 网络命名空间禁外网。Windows CI 走 weak（④自动跳过）、
#  强隔离仅生产 Linux 验证。纯 numpy 秒级、零新物理、零回归，无权豁免必进 core。
#  CI core 158->159。
    "run_solver_writer_sandbox_smoke.py",
    # v0.9.70（T1-B-W4）：2D p-n 结漂移-扩散+连续性内核（Gummel/SG）vs Sze 短二极管闭式。
    #  4 判据：①正向 I(V) 比对短二极管 golden（实测 ~4.6% < 8%）②判据D 网格收敛单调
    #  ③反向 N_A×1.1 信号 ~1.7% ≫ 噪声 ④T1 不作 ORACLE 守卫。纯 numpy+scipy 秒级、零新
    #  物理、零 A 级/DEVSIM 依赖，无权豁免必进 core。CI core 164->165。
    "run_t1b_drift_diffusion_2d_smoke.py",
    # v0.9.71（T1-C-W5）：探测器带宽 B 档真求解（经 T1 电学内核：耗尽区真实场剖面 E(x)
    #  + 速度饱和 v(E) 逐时步漂移 Ramo-Shockley 感应电流 → FFT 频响 3dB）vs B33 RC 闭式
    #  + Sze/Lucovsky 渡越闭式 0.44·v_sat/W。4 判据：①正向 f_tr(数值)≤闭式且 f_total≤f_rc
    #  （渡越惩罚≥0）+ 与 B33 锚跨模块一致 ②判据D 加密单调收敛 ③反向 W↑⇒f_tr↓ 且惩罚↑
    #  ④T1 不作 ORACLE 守卫。纯 numpy 秒级、零新物理、零 A 级/DEVSIM 依赖，必进 core。
    #  CI core 165->166。
    "run_t1c_w5_detector_bandwidth_smoke.py",
    # v0.9.72（T1-C-W6）：APD 雪崩载流子输运 B 档真求解（经 T1 电学内核：反偏耗尽
    #  三角场 E(x) + van Overstraeten–de Man 电离系数 → 精确 1D 局部电离积分 M(V)
    #  （两解析极限机器精度退化）+ 固定种子 MC 雪崩链（母载流子存活分支）→ M/F）
    #  vs Miller/McIntyre 闭式（B33 同源）。4 判据：①正向解析极限+MC↔ODE（<5%）
    #  +F↔McIntyre（<10%）+跨模块一致+n_eff 误差公开 ②判据D n_x 加密单调收敛
    #  ③反向 N_D↓⇒V_br↑ / V↑⇒M·F↑ / 固定种子可复现 ④T1 不作 ORACLE + 击穿区必 raise。
    #  纯 numpy+stdlib 秒级、零新物理、零 A 级/DEVSIM 依赖，必进 core。CI core 166->167。
    "run_t1c_w6_apd_avalanche_smoke.py",
    # v0.9.73（T2 第3阶段 · 自证桩换锚 sprint U4+U5+U6）：把实证语料
    #  E-GE-PD-RESP（Ge p-i-n 响应度）/ E-MZM-VPI-18（Si 耗尽 MZM Vπ·L）从「未接线语料」
    #  升级为**经 T1 内核的独立候选**，量子 T1 诚实降级为量级带。13 判据（每段 4 条）：
    #  U4：①正向 R=0.997 落实测 1.1 量级带（|diff|=2.06σ 显式披露）②判据D n_x 加密
    #      |R−R_ref| O(dx²) 单调 ③反向 L_Ge↓⇒R↓ ④T1 不作 ORACLE 双向
    #  U5：①正向 Vπ·L=0.712 落量级带 + E_max 比↔解析 √(Vbi(V)/Vbi(0)) 1.84% 物理校验
    #      ②判据D 峰值|Δn| O(dx²) 单调（Δn_eff 网格无关 1.2e-3）③反向 N_A↑⇒Vπ·L↓ ④守卫
    #  U6：①语料 A 级 ②量级带判定器真可证伪（带内 PASS/带外 FAIL）③诚实门禁：量子 T1
    #      锚未虚报进 BENCHMARK_DEFS ④honest_tier=order-of-magnitude-band。
    #  🔴 诚实档 degraded_ordinal：U4/U5 残差主成分为未公开器件几何/材料假设（模式分布/
    #  结位、收集窗口、Soref 高掺杂端适用域），非数值误差；不放宽 tol 去凑。
    #  纯 numpy、零新物理、零 A 级/DEVSIM 依赖，必进 core。CI core 167->168。
    "run_t2_anchor_upgrade_smoke.py",
    # v0.9.75「根治提交噪声」：受跟踪报告必须是输入的**确定性函数**（相同输入 ⇒
    #   字节一致）。此前每次跑 harness/smoke 都把 reports*/ 下的证据重写成带
    #   wall-clock 时间戳、耗时、浮点末位抖动的新内容 ⇒ git status 常红、提交噪声。
    #   本 smoke 正反两面守：① canon 去 volatile 键 + 浮点归一 ② report.format_*
    #   双跑字节一致 ③ 反向——改真实 golden 必须产生 diff（不可过度归一掩盖真变化）
    #   ④ 写入器源码 lint（不得再有 生成时间/裁决时间/闭环耗时/datetime.now）。
    #   🔴 v0.9.199（D-94~D-98 同族专项）：28 判据 —— 新增 ⑬「快照 == 现算」
    #   （D-94~D-98 五生成器子进程重跑 → 字节对拍（`det.eol_lf` 归一，防
    #   `core.autocrlf=true` 签出 CRLF 假红）+ 反向探针三向）+ perf 两份计时类
    #   钉基线 schema 存活 + det.scrub 单元判据；_KNOWN_UNREGISTERED 棘轮 7 → 2。
    #   纯标准库、秒级、零依赖 ⇒ 必进 core。CI core 168->169。
    "run_report_determinism_smoke.py",
    # v0.9.76（U3 · 自证桩换锚 sprint）：E10 微环 FSR 独立 n_g 闭式交叉验证护栏。
    #   独立半矢量直波导 n_g → 闭式 FSR=λ²/(n_g·L) 与实测 8.6nm 残差 +0.31nm(+3.6%)，
    #   诚实降级 degraded_ordinal（残差主成分=弯曲效应几何不对齐，非数值噪声）。
    #   12 判据（登记防回退 / 正向 PASS / C4 防火墙非循环 / 判据D 几何可证伪 / 反向 L=90µm 翻转 FAIL）。
    #   纯 numpy/scipy 亚秒级、零新物理、零 A 级/DEVSIM 依赖，无权豁免必进 core。CI core 169->170。
    "run_e10_ring_fsr_smoke.py",
    #   v0.9.77 · 反向偏压模型局限诚实护栏：正偏 V≥0 收敛可用 / 反偏 V<0 必带 reverse_bias_unvalidated
    #   标志（防未来重构静默移除局限披露）。纯 numpy/scipy 亚秒级、零新物理、零 A 级/DEVSIM 依赖，必进 core。CI core 170->171。
    "run_t1_reverse_bias_limitation_smoke.py",
    # v0.9.77（P1(b)）：agent_verify ↔ link_physics_harness 隐式 dict 契约结构断言守护。
    #   生产者 link_physics_harness 返回 {status,b19,energy_conservation,no_missing_models,
    #   routing_complete,...}，消费者 agent_verify.py:96,105-108 按 key 取 → 任一侧改名即
    #   KeyError 且无门禁保护（① 评审残留 P1）。本 smoke 断言返回 dict ⊇ 消费 key 集 +
    #   类型/取值域符合，7/7 PASS。纯标准库 + lda_chain/lda_harness import，亚秒级、无
    #   torch/numba/cupy/meep 重依赖，无权豁免必进 core。CI core 171->172。
    "run_agent_verify_link_contract_smoke.py",
    # P1-3 四层系统 S9 立项前红线闸门自检（建议 A：每层挂 VMM 锚 ≥ self_certified）：
    # G1 主权(C级不借Meep/Tidy3D) / G2 LLM不进判决 / G3 四层全 ADMISSIBLE
    # （L1 B14方法学独立 + L2 Reck定理 高于门槛；L3/L4 Tier-1 自证桩，不虚报）/
    # G4 不虚报 / G5 外置激光可绕；并断言引擎重构机器精度。
    # 纯 numpy、零 A 级/DEVSIM 依赖，无权豁免必进 core。CI core 172->173。
    "run_four_layer_redline_gate_smoke.py",
    # 🔴 v0.9.78（P0-1 覆盖护栏）：lda_agent 三处独立验收入口此前无 CI 护栏，
    # 与全库「CORE_SMOKES 强护栏」叙事不一致。各自最小门禁（单点/单基准，轻量）：
    # ① 真 2D 波导 dual-PASS（时域 FDTD × 频域 slab ORACLE 双法互验）② 器件级
    # voxel_field 几何闭环（stack vs voxel 逐位一致）③ κ_c(gap,λ) PDK 标定单点
    # 有限+物理合理带。均纯 numpy、零 A 级/DEVSIM 依赖、无权豁免必进 core。
    # CI core 173->176。
    "run_verify_waveguide_2d_smoke.py",
    "run_verify_voxel_pipeline_smoke.py",
    "run_calibrate_kappa_grid_smoke.py",
    # 🔴 v0.9.83（P1-1 自证桩锁定纪律）：把「PR 必接独立候选」从人工纪律升级为机器断言。
    # 四判据：① 三分类推导有效 ② 棘轮上限 self_certified<=18（只减不增，新增自证桩必拦）
    # ③ 无锁定原因=0（每桩须带 terminal_tier1/design_rule_anchor/t2_blocked/re_review 之一）
    # ④ 反向测试（无锁语义输入必须 NotImplemented->None；四类标记可识别）。纯 numpy 秒级。
    # CI core 177->178。
    "run_self_certified_lock_smoke.py",
    # 🔴 v0.9.112（波次 1 · 2026-09-19 全面代码审计 F-11/F-12/F-13/F-15 清偿）：
    #   静态卫生棘轮常驻护栏。审计实测受跟踪 507 py 有 pyflakes 告警 344 条
    #   （F401×244 / F841×71 / F541×25 / F811×4）；波次 1 清理后把基线钉成**棘轮**
    #   （只降不升）：F401≤201 / F841≤12 / F541=0 / F811=0 / F821=0 / OTHER=0。
    #   两条反向测试证明「违规检测器真会响」（非假绿）。纯标准库 + pyflakes、实测 <3s，
    #   按准入准则（<5s 且无重依赖）无权豁免，必进 core。
    #   依赖：pyflakes（requirements.txt 必装段 + ci.yml industrial-regression pip 已同步）。
    #   CI core 178->179。
    "run_pyflakes_ratchet_smoke.py",
    # 🔴 v0.9.113（波次 2 · 审计 F-07 清偿）：**助手重复棘轮**常驻护栏。
    #   审计记「check() 复制 86 份」；波次 2 AST 复测给出精确结论：全仓 97 处
    #   `def check(`（36 个结构类），其中 50 处抽到 `lda_harness/smoke_kit.py`、
    #   T1 红线守卫 6→1 抽到 `lda_solver/redline.py`。余量钉成棘轮（只降不升）：
    #   `def check(` ≤53 · 逐字重复组涉及文件 ≤30 · smoke_kit 接线 ≥70
    #   （v0.9.114 随本轮成果收紧 69→70：`run_bounty_ledger_smoke` 删死码时归一，
    #   成为第 70 个接线方 —— 按「实测值即基线 · 棘轮只收紧」同步）。
    #   🔴 关键判据 **J7**：6 个 T1 数值内核的 `guard_t1_not_oracle` 必须
    #   **绑定到同一个函数对象**（`partial.func is`）——任何一处退回本地复制即红；
    #   另加 5 条反向测试（基线调低 / 合成 2 处守卫 / 接线不足 / force_oracle 必
    #   raise / is_oracle 必 raise）证明判据真会变红。纯 AST + 6 次轻量导入、实测 <3s，
    #   按准入准则（<5s 且无重依赖）无权豁免，必进 core。
    #   CI core 179->180。
    "run_helper_dup_ratchet_smoke.py",
    # 🔴 v0.9.116（item 1 清偿 · `run_tapeout_smoke` 秒级 id 假红血案）：
    #   **smoke 隔离棘轮**常驻护栏。血案：`run_tapeout_smoke` 用
    #   `int(time.time())`（秒级）作唯一 id，而防重守卫的 pending 记录**跨进程
    #   共享持久库**（该 smoke 三处提交均不传 `proposals_path` ⇒ 写仓库内
    #   `lda_pdk/empirical_proposals.json`）⇒ 同秒重跑必假红，且实测残留 38 条
    #   测试垃圾（100% 为该 smoke 所写）。根因 = **秒级 id × 共享持久库** 两条件
    #   叠加（缺一不复现，已由 2×2 冻结时钟矩阵坐实）。
    #   判据：I1 mutator 调用必传 path · I2 无 `int(<…>.time())` · I3 无 `strftime`
    #   · I4 扫描非空洞（防空集上空洞为真）· I6 共享库无测试署名残留
    #   · I7/I12 反证对照 · I8~I11 四条反向测试（证明判据真会变红）。
    #   纯 AST + 一次 json 读取，实测 <0.2s，按准入准则（<5s 且无重依赖）必进 core。
    #   CI core 180->181。
    "run_smoke_isolation_ratchet_smoke.py",
    # 适配器分片布局契约（v0.9.117 · 审计 F-08 巨石拆分 T2.2 的**专用**门禁）。
    #   `verification_adapters.py` 拆为 `_adapter_core` + `_adapter_p1..p6` 后，
    #   最大风险是 facade **少加载片 / 换片序 / 片内新建注册表** ⇒
    #   `BENCHMARK_CANDIDATES` 静默少项或改序（其插入序即全仓遍历序），
    #   而账本三分类随之变化。判据：L0 facade+分片可导入 · L1 注册表单一实例
    #   · L2 六片全加载 · L3 装饰器唯一 · L4 逐片「AST 静态计数 == 运行时贡献数」
    #   · L5 合计==注册表长度且键唯一 · L6 装配顺序契约 · L7 DEFS 引用完整性
    #   · L8 re-export 契约 · L9 磁盘片数==契约片数 · L10 反向（只加载 p1
    #   ⇒ 必少项，证明判据真会变红）· L11 反证对照 · L12 自食其规则。
    #   反向突变实测：换片序 ⇒ 仅 L6 红；片内遮蔽装饰器 ⇒ L3/L4/L5/L7/L10/L11 红；
    #   少加载片 ⇒ L0 红（facade NameError）。
    #   纯 AST + 一次子进程导入，实测 ≈1s。CI core 181->182。
    "run_adapter_shard_layout_smoke.py",
    # 超时预算棘轮（v0.9.118 · 波次 6 T6.1 · 源自 v0.9.112/v0.9.116 两次同族复发）。
    #   「耗时随锚数增长、预算未同步上调」这一缺陷**已复发两次**，且"何时该重标定"
    #   此前只存在于本地辅助脚本 `scripts/ci_core_batched.py` 跑完打印的体检里
    #   （不是门禁 ⇒ 没人看就不存在）。本 smoke 把它升格为 CI 会红的机器纪律：
    #   基线 `lda/timeout_budget_baseline.json`（@10 线程 · 跨轮实测上界 · 剔截断）
    #   ⇒ 判据：B5 覆盖完备 · B6 无死行 · B7 基线自洽 · B8 硬闸（余量 ≥2×）
    #   · B9 目标棘轮（低于 3× 的项数只降不升）· B10/B11 基线陈旧判据
    #   （锚数 / CI core 成员数变化 ⇒ 基线作废）
    #   · B12~B16 五条反向测试（证明判据真会变红）· B17 自食其规则。
    #   纯 JSON + 两次导入，实测 ≈0.5s。CI core 182->183。
    "run_timeout_budget_ratchet_smoke.py",
    # 🔴 v0.9.119（走法一主权版图证据集护栏）：把 examples/sovereign_evidence/ 的
    #   8 例主权版图（DRC/LVS 双闸，含 4×4 MZI 网格 P&R 计算核可行性证明）接入
    #   核心门禁——主权链任何改动破坏任一例即 FAIL。纯 numpy 亚秒级（8 例约 <4s）、
    #   无 torch/numba/meep/tidy3d 重依赖，按准入准则无权豁免，必须进 core。
    #   CI core 183->184（计算核作为第 8 例并入同一 smoke，未新增 smoke）。
    "run_sovereign_evidence_smoke.py",
    # 🔴 v0.9.120（P0.1 WDM 网格 P&R · 战略头号升级）：给光子张量核加**波分复用维**
    #   ——每波长面独立 Clements N×N 网格（复用已证 mesh_pnr 分解/版级保真度 1.0）
    #   + 微环 add-drop 解/复用（物理锚 R=m·λ/(2π·n_g)）+ 单 LinkModel 单次主权
    #   DRC/LVS（ACCEPT 0 违规）。20 判据含**两条反向护栏**：断下路 net ⇒ LVS REJECT；
    #   非酉 U ⇒ 分解/保真护栏亮红。纯 numpy，实测 ≈0.37s，按准入准则（<5s 且无重
    #   依赖）无权豁免，必须进 core。
    #   ⚠️ 血案固化：`port_abs` 组件索引缓存按 (placement,link) 身份**只建一次**，
    #   而本模块在同一 link 上**逐面增量 add_device** ⇒ 后续面端口查不到、回落到
    #   器件原点 ⇒ LVS 135 违规（几何全对，根因在缓存陈旧）；修法=每次 add_device 后
    #   `_port_abs_cache_clear()`。另：解/复用路由须用**反序/同序 L 型走线**（目标端口
    #   同 x ⇒ 直连对角必「扇入交叉」判 short_cross），单调性由环 x 与面 y 次序相反保证。
    #   CI core 184->185。
    "run_wdm_mesh_pnr_smoke.py",
    # 🔴 v0.9.121（电域裁定 ①② 落地 · 「逐步解锁」四项决议之 1、2）：
    #   ① **商业求解器 / 自研内核解永不作 golden**（含「二级 golden」）—— 仿真值
    #      ≠ 实测事实；`OracleKind` 把「事实 vs 计算」下沉为可判枚举，二级 golden
    #      机制整体禁用（否则可证伪退化为「另一个黑盒说它对」）。
    #   ② **外部 ORACLE 标定窗口写入 `honest_tier`**：声称已标定者必须落在**已签字**
    #      窗口内（W1 无签字窗口 / W2 量不符 / W3 无人类签字人 / W4 曲线类 /
    #      W5 **超窗** ⇒ 全 raise）。窗口登记表当前为空（路径 ④ 未启用）⇒ 零假绿。
    #   ⚠️ 血案固化：本 smoke 自 2026-09-11 建成起**从未进任何回归集**（与
    #      `run_production_smoke` 同类静默缺口 —— 契约守卫存在但 CI 对它无感）。
    #   14 组判据 = 7 条反例 + 2 条「合法必过」；纯 import 级，实测 <0.5s，
    #   按准入准则无权豁免。CI core 185->186。
    "run_real_machine_oracle_contract_smoke.py",
    # 🔴 v0.9.145 P2.4（真机 ORACLE 接入示例流转 · 承接 P1.3 M6 实证语料 73→122）：
    #   real_machine_oracle_example.py 演示 literature_measured 语料经
    #   EmpiricalAnchor.resolve → RealMachineMeasurement → register 的活流转；
    #   本 smoke 固化「正向 A 级接入 + 不拟合回算 / 非方法学独立 / 不可溯源
    #   三道反向全拒」。纯 import 级 + 实证语料只读，实测 <1s，无权豁免。
    #   CI core 230->231。
    "run_real_machine_oracle_example_smoke.py",
    # 🔴 v0.9.145 P2.4（import 边界门禁）：AST 扫描内核模块不得反向 import
    #   real_machine_oracle（含桥接示例层），且可选层仅依赖 lda_pdk + 标准库
    #   （单向依赖）。把「内核零依赖不被污染」从约定下沉为机器守卫。纯 AST
    #   静态、秒级。CI core 231->232。
    "run_real_machine_oracle_import_boundary_smoke.py",
    # 🔴 v0.9.122（U1 · WDM **共享网格** P&R —— 内部总结 §4.2 第一梯队首项 / §4.4 执行序第 1 项）：
    #   v1（v0.9.120）把 K 波长实现为 **K 套独立网格垂直堆叠** ⇒ 面积 ∝ K。
    #   U1 改为 **K 波长共享同一套物理网格**（同一组 MZI / 同一位相配置），
    #   波长作并行维 ⇒ 吞吐 ×K、面积 = 单面（实测比值 = 1/K = 0.25）。
    #   23 判据 = 共享语义（n_mzi = N(N−1)/2 而非 K×）+ 面积判据（footprint < K×单面）
    #   + 保真度机器精度（参考波长）+ DRC/LVS（继承 grid2d 已证）+ **色散量化**
    #   （诚实边界：φ(λ)∝1/λ ⇒ K 波长并非完全等价，报告量化偏差而非宣称等价）
    #   + λ 接口预算 + **4 条反向护栏**（面积判据可区分共享/复制 · 宽波长窗口下色散判据
    #   必破 0.999 · 非酉 U 分解拒绝 · 断 rail net ⇒ LVS REJECT）。
    #   ⚠️ 架构结论固化（写进模块 docstring）：**单层平面波导上「N 轨 × K 波长各自独立源」
    #   是 K×N 完全二分交叉（非平面）** ⇒ 波分复用/解复用必须落在**光接口层**
    #   （片外 AWG / 异质集成微环阵列）；v1 能单层签核正是因为它把波长**空间化**成
    #   K 个不相交的面（代价 = 面积 ×K）。U1 的「面积 ×K→×1」以此为前提。
    #   纯 numpy 复用 build_mesh_pnr(grid2d)，实测 ≈0.05s，按准入准则（<5s 且无重依赖）
    #   无权豁免，必须进 core。CI core 186->187。
    "run_wdm_shared_mesh_smoke.py",
    # 🔴 v0.9.123（U5 · 编译器 / AI 框架前端 —— 内部总结 §4.2 第一梯队 / §4.4 执行序第 2 项）：
    #   把「网络矩阵」编译为「合法酉 + 驱动电压清单 + 保真度报告」，并**诚实处理非酉**。
    #   复用既有已证资产作底座（clements_rect_decompose / _rect_column_assignment /
    #   mesh_rect_*_fidelity / mesh_drive_manifest）—— 复用数学函数 ≠ 与版图链路耦合
    #   （本前端**不**跑 DRC/LVS/GDS）。
    #   69 判据 = A 酉路径精确实现(8) + B 非方阵「最近部分等距 + 正交补全」(11，含
    #   **独立重算**端口块/酉性 2 条 —— 不读模块自报值) + C 闭式解一致性(4) +
    #   D 增益/夹持量化(8) + E 网络汇总(6) + F CSV 格式/行数(6) + G JSON 只读输入(2) +
    #   H 🔴 边界守卫**双向**(7：4 反例 + 3 合法必过) + I 反向护栏(7) + J 与独立重算的
    #   分解逐元素一致(2) + K 披露项存在性(8)。
    #   🔴 三条诚实边界固化：① 只做线性（酉）映射 —— 非线性（ReLU 等）**不在**范围；
    #   ② 非酉 ⇒ 只能实现**最近部分等距**，残余有闭式解（β*=Σσ/k、res²=Σσ²−(Σσ)²/k）
    #   且**恒 > 0**，不得宣称精确实现；③ σ_max>1（含增益）⇒ 被动网格须先按 β=1/σ_max
    #   衰减，夹持**有损**且损失必须报出。
    #   ⚠️ 本轮踩坑固化：v1 曾「先把 m×n pad 成 N×N 再求最近酉」⇒ 补零行被填成非零、
    #   残余被结构污染（实测 4×16 层相对残余虚高到 4.64）；正解 = **对原 m×n 求最近
    #   部分等距**（残余尺度正确）+ 正交补全为 N×N 酉，硬性质 U_full[:m,:n] == U_p。
    #   纯 numpy 零外部依赖（无 torch/onnx），实测 ≈0.3s，按准入准则（<5s 且无重依赖）
    #   无权豁免，必须进 core。CI core 187->188。
    "run_compiler_frontend_smoke.py",

    # 🔴 v0.9.124（U3 · 微环 κ_c 的 FDTD 精确回填 —— 内部总结 §4.2 第一梯队 / §4.4 执行序第 3 项）：
    #   把 `wdm_ring_anchor` 一直沿用的**解析经验占位**（`gap_to_kappa`，κ_ref=0.35 /
    #   L_ev=0.15µm / 与 λ 无关，D-37 —— 模块 docstring 自认「解析上界作占位」）接到
    #   D-55/D-60 的 **2D FDTD 标定**，并把**标定自身的可信度**机器化。
    #   63 判据 = A 契约/参数校验(11，含「合法必过」) + B `classify_trust` 纯函数穷举(9，
    #   含 §边界 0.6 整 vs 0.600001) + C `convergence_report` 合成序列(10，**含本轮真实
    #   血案复现**：残差 [0.002210, 0.013622] 非单调) + D 解析对比(5) + E 取数接口(6) +
    #   F 端到端 FDTD 三档(9) + G 粗档扰动 + λ 依赖(3) + H 回填入口(9：几何逐位一致 +
    #   k_ring/离散度**独立重算**)。
    #   🔴 四条诚实边界固化（写进 `RING_KAPPA_DISCLOSURE`，smoke 断言键存在）：
    #   ① **判据 D（残差严格单调）在本实现下不成立** —— 实测 gap=0.30 可信残差
    #      [0.002210, 0.013622, 0.001282]、gap=0.25 为 [0.001680, 0.005019]，**均非单调**
    #      ⇒ **不声称 FDTD κ_c 已收敛**，只报**跨网格离散度**（实测 78.0%）作为真实不确定度。
    #      根因 = 阶梯离散的**有效 gap** 随 dl 非单调变化，而 κ_c 对 gap 指数敏感
    #      （L_ev≈0.1µm ⇒ 0.02µm 的有效 gap 误差 ⇒ ~20% 的 κ_c 变化）。
    #   ② **解析模型是占位上界，不是真值** —— FDTD/解析偏差实测 **13–38×**（λ=1.55 时
    #      33.36×），远超 §4.2 的 10% 设计预算。
    #   ③ 🔴 **10% 设计预算未达标（诚实暴露，不粉饰）** —— 解析侧 1200–3700%、
    #      FDTD 跨网格 30–55/78% ⇒ 「精确回填」**不成立**，只交付「带不确定度的取数接口」。
    #      判据 F6/F7 断言的正是**这两件事实必须被如实报出**；若有人把模块改成
    #      「总是达标 / 总是收敛」，C2/F6/F7 立刻变红。
    #   ④ 2D 无垂直限制 ⇒ 绝对值系统性偏离 3D；FDTD 单点 2.7s(dl16)/6–9s(dl20)/
    #      18–21s(dl25)/95s(dl30) ⇒ **不可在 P&R / 设计时跑**，运行时只走标定表。
    #   另：粗网格（dl16 · gap=0.25）给出 cf1=0.888 饱和的**假结果**（κ 虚高 ~3×），
    #   必须被 `classify_trust` 挡住 —— 判据 G1 反向守护之。
    #   实测 ≈53s（三档 FDTD 为主），低于默认 300s 预算的 1/5 ⇒ 无需登记覆盖表。
    #   CI core 188->189。
    "run_ring_kappa_calib_smoke.py",
    # 🔴 v0.9.125（U4）：微环权重库（MRR 替 MZI 做幅度控制）常驻门禁 —— 75 判据，
    #   覆盖：闭式正反演（往返 5.6e-15）· κ ∉ [0,1] / w > a **必 raise 不静默截断** ·
    #   与 D-37 采样谱峰 + Q 分解**独立重算**交叉验证 · 选择性×权重**冲突目标**
    #   （FWHM 5% 预算 125pm < 地板 143.7pm ⇒ 不可行）· **双旋钮位深**（gap 档位极差
    #   8.13bit 达标 vs 单点 12.32bit 高估 1.52× 并列反面对照；失谐 κ=0.147 ⇒ 2.91bit
    #   **不达标**如实报出）· 面积 1.22% ≤ 10%（真实 π 相臂 1000µm，与
    #   mesh_drive_manifest 同源）· 权重库**默认已签发表**、表外权重显式标注**不静默外推** ·
    #   与 U1 共享网格共网格保真度保持 1.0。
    #   纯解析/查表/已证网格，**零 FDTD**（不跑 3D）⇒ 实测 **0.36s**，亚秒级无重依赖，
    #   按准入准则无权豁免，必须进 core。CI core 189->190。
    "run_ring_weight_bank_smoke.py",
    # 🔴 v0.9.126（U7 · 损耗感知编译）：把 D1 的路径损耗方差口径从**保守上界**升级为
    #   **可机器化证明的精确核算**，并把「编译层到底有没有自由度」机器化。判据要点：
    #   ① D1 的 `IL_short`（col_pitch + 1 抽头）**物理不可实现**（实测 ratio 2.33/4.59/9.12）；
    #   ② 精确 IL_var 相对 D1 **文档口径**下降 **39.60% / 55.33% / 60.54%**（>=20% 达标）；
    #   ③ `deg` 多集 {N/2, N/2, N…N} 对 10 种合法变换**不变** ⇒ **编译层自由度 = 0**；
    #   ④ 变长列降 L_bus 6.39%/6.10%/4.94%，但 **IL_var 不变**（只降 IL_mean）；
    #   ⑤ 口径漂移对照：D1 文档含 1.3 轨切换余量 vs manifest 实现漏 1.3。
    #   纯几何 + 格点 DP + 既有 `build_mesh_pnr`（**零 FDTD** · 不跑 3D）⇒ 实测 **0.32s**，
    #   亚秒级无重依赖，按准入准则无权豁免，必须进 core。CI core 190->191。
    "run_loss_aware_compile_smoke.py",
    # 🔴 v0.9.127（U6 · 良率 / 容错映射 —— 条件式设计）：把「网格有没有结构冗余 /
    #   硬失效能不能靠重编译救回 / 冗余方案在高器件失效率下划不划算」机器化。
    #   ① 自由度账：n_params = 2·n_mzi + N = N² = n_dof ⇒ **结构冗余 = 0**；
    #   ② 三硬失效模式（stuck_bar / stuck_cross / phi_dead）冻结 1 个参数 ⇒ 可用
    #      N²-1 < N² ⇒ 实测 f_best < 1（**软件不可精确修复**，与 U7「编译层对
    #      IL_var 自由度 = 0」同源）；③ θ 漂移（可标定）参数全自由 ⇒ 实测可精确
    #      重编译回 1（双向对照，证明判别力）；④ N=2 严格闭式锚（θ≡0 ⇒ 可达集 =
    #      对角子群）与数值重编译**逐位一致**（差 0.000e+00）；
    #   ⑤ 条件式良率：站点 1:1 热备在 p_switch ≈ p 时**净亏**；整网格双模冗余
    #      交叉点 N=6（N=16: 0.887→0.956）⇒ **冗余该不该做由开关失效率决定**；
    #   ⑥ 反解「达 99% 网格良率所需器件失效率」作为**可写进 PDK 规格**的硬数字。
    #   🔴 p / p_switch **都是假设、非实测**（缺 foundry 良率真值 ⇒ 结论条件式）。
    #   纯几何 + 确定性最小二乘 + 既有 `build_mesh_pnr` 分解（**零 FDTD** · 不跑 3D）
    #   ⇒ 实测 **5.4s**（69 判据 · 12/12 突变探针全红），无重依赖，
    #   按准入准则无权豁免，必须进 core。CI core 191->192。
    "run_yield_fault_tolerance_smoke.py",
    # 🔴 v0.9.127（U8 · 非易失权重后端 PCM/Sb₂Se₃ —— **条件式设计**）：把「PCM 能不能
    #   替掉热调相移器」的**设计接口 + 参数化预算**机器化，并把三条不利结论钉死：
    #   ① **PCM 的幅度域动态范围只有 0.2 dB**（= 2×0.1 dB/π 文献锚）⇒ 它是**相位**元件
    #      不是衰减元件（与 U4 微环 a=0.9913 ⇒ 0.038 dB 同类，只是大 5.27×）；
    #   ② **静态功耗省量 100% 但绝对瓦数不可引用** —— 项目内部两个热功耗口径相差
    #      **12.96×**（B29 物理锚 4.6296 mW/mm vs P2 工艺假设 60.0 mW/mm）；
    #   ③ **位深 7-bit 是文献值、不是本项目标定值**（与 U4「绝对定标差 39.5×」同源）。
    #   判据要点：φ→c 闭式正反演（机器精度）+ c ∉ [0,1] 必 raise（不静默截断）·
    #   周期等价 `c=1.0 往返得 0.0` 钉住 · dB 域位深 == 文献位深的**模型恒等式** ·
    #   线性 T 域单点口径只高估 **1.0233×**（远小于 U4 的 1.52×，因 IL∝c 线性）·
    #   retention「>10yr」是**下界** ⇒ 20 年地平线如实报 `False` · endurance 盈亏平衡
    #   `27397.26 次/天` · break-even 占空比 `d*=1/k=0.1` · 与 `mesh_pnr.mesh_drive_manifest`
    #   的**同形性机器判据**（4 个必需共有键）+ 与 U4 权重库同键 · 与 U4/U7 的**跨模块
    #   同源取数**（上游漂移即红）· 「热光臂 0.2 dB == PCM 全摆幅 0.2 dB」是**圆整数字
    #   巧合**已被显式标注。
    #   🔴 **三条红线机器守卫**：`guard_no_foundry_process_truth`（键名扫 foundry/TCAD/
    #   工艺角；**豁免**声明键自身，否则守卫恒红=无用）· `guard_all_anchors_are_not_measured`
    #   （任何锚标 is_measured=True ⇒ raise：本项目**无任何 PCM 实测**）·
    #   `require_numeric_anchor`（文献缺数字如 GST 的 dB/π ⇒ raise，**宁缺毋滥不发明**）。
    #   🔴 **两处自纠**：① 守卫的键扫描把**必需**声明键 `foundry_process_truth_used`
    #   也判违规 ⇒ 守卫按构造恒红、等于没有 ⇒ 显式豁免该键并加「可满足性」判据；
    #   ② 早期加的 `PHASE_ERR_REL_TOL` 浮点容差**无法被任何突变探针证明必要**
    #   （M09 删掉它后判据仍全绿）⇒ 按「没验证过的护栏不算护栏」**删除死护栏**。
    #   纯解析（**零 FDTD** · 不跑 3D · 不做热电光闭环）⇒ 实测 **0.31s**
    #   （139 判据 · 18/18 突变探针全红 + sha256 还原），亚秒级无重依赖，
    #   按准入准则无权豁免，必须进 core。CI core 192->193。
    "run_nonvolatile_weight_backend_smoke.py",
    # 🔴 v0.9.127（U10 · 校准固件（闭环 per-MZI 热/相）—— **协议设计**）：把「标定
    #   到底能不能**定出**参数」「能不能宣称已校准」机器化，并把三条不利结论钉死：
    #   ① **纯功率（强度）读出在结构上不可解**：单波长功率 Jacobian 秩 = **(N−1)²**
    #      （一般位置取等），亏缺 = **2N−1**；其中 `argD`（输出相位）N 维的 Jacobian
    #      块**恒为 0**（`|U|²` 不含输出相位，与 λ 无关）⇒ 结构性障碍，软件不可修
    #      （与 U6「结构冗余 = 0」、U7「编译层自由度 = 0」**同族**）；
    #   ② 🔴 **多波长（WDM）不提升秩** —— K = 1/2/4、间隔 0→100 nm 秩**恒为 (N−1)²**
    #      ⇒ 「WDM 标定地基」**不是**解锁路径（这条**否决**了它作为解法）；
    #   ③ **相位敏感（复场）读出单波长即满秩 N²**，σmin/σmax 改善 25.6×/37.7×/107.1×
    #      （N=4/6/8）⇒ 标定固件**必须**基于相干探测 + 相位参考。
    #   判据要点：解析 Jacobian（**乘积法则 + 补回共轭**）与**地面真值 FD(|U|²)**
    #   逐位一致（相对差 ≤ 4.8e-10，N=2..8）· 秩定律 = (N−1)² / N² · 亏缺 = 2N−1 ·
    #   **DFT 退化族**秩低于定律（N=4:8 · N=6:21 · N=8:44，与 U6「DFT 退化角」同源）·
    #   σ 深谷 ~1e10..1e13（秩判据不敏感于阈值微调）· 标定**状态机**（8 态 ·
    #   非法转移/缺证据键必 raise）· 自检判据 **S1..S7**（本项目 S4/S5/S6/S7 必红，
    #   预期 3/7）· 与 `mesh_drive_manifest` / U8 驱动清单的**同形性机器判据** ·
    #   WDM 标定地基接口（`basis_ready=False`）。
    #   🔴 **三条红线机器守卫**：`guard_no_foundry_process_truth`（键名扫 foundry/TCAD/
    #   工艺角；**豁免**声明键自身，否则守卫恒红）· `guard_anchor_kind_eligible`
    #   （`kind` 必须 ∈ {PDK 工艺角, 实测标定数据} ⇒ **literature/simulation 不算物理锚**）·
    #   `guard_calibration_requires_anchor`（**核心门**：任何 `claim == "calibrated"`
    #   必须绑定合格物理锚 ⇒ 本项目**永不可**宣称已校准，终态 `BLOCKED_NO_ANCHOR`）。
    #   🔴 **四处自纠**：① 功率行早期写成 `2·Re(U ⊙ dU)`（**少共轭**）且差分验证用同一
    #   错式 ⇒ **循环验证**「自洽」却全错（真秩被伪造成 N²−1；真值实为 (N−1)²）⇒
    #   改为与 **FD(|U|²)** 比对；② 列序的键误用 `b[0]`（模式对下标 j，不同列可重复）
    #   ⇒ 列重叠加缺失、秩被压成 ~N ⇒ 改以 **`bs_list` 下标**为键；③ 锚字段名
    #   `is_true_process_truth` 含 forbidden 令牌 `process_truth` ⇒ 守卫对**唯一合法
    #   路径恒红**（不可满足）⇒ 改名 `is_attested` 并加「可满足性」判据；
    #   ④ `CALIBRATED` 的准入条件曾**两处各写一份**（`CAL_EVIDENCE_REQUIRED` +
    #   `advance()` 内硬编码元组）⇒ 突变探针 M11 **抓不住** ⇒ 收敛为单一真值来源
    #   `CALIBRATED_TRUTH_KEYS` + 「派生一致」判据。另：FD 秩估计的步长取 1e-5
    #   （h=1e-6 时噪声 ~1.1e-10 **正好压在** 1e-10 秩阈值上 ⇒ N=8 多出 1 个伪非零）。
    #   纯解析（**零 FDTD** · 不跑 3D · 不做热电光闭环）⇒ 实测 **0.62s**
    #   （152 判据 · 25/25 突变探针全红 + sha256 还原），亚秒级无重依赖，
    #   按准入准则无权豁免，必须进 core。CI core 193->194。
    "run_calibration_protocol_smoke.py",
    # =====================================================================
    # 🔴 v0.9.133（P4 物理深度补齐 · G11 + G16 接线 · CI core 200->202）
    # 🔴 v0.9.134（P4 物理深度补齐 · G13 时域色散/各向异性/非线性 接线 · CI core 202->203）
    #
    # 规划出处：`LDA_internal_design_plan_2026-09-23.md` §5.5 P4 与 §6 里程碑 M-4
    #   ——出口判据 verbatim：**「真 PML 回反射机器可证下降 + 判据 D；非矩形几何
    #   可体素化」**。两项各配一个驻留门禁，均**不修改**既有默认路径 ⇒ 既有锚数值
    #   零影响（下面的 ⑩/结构守卫即该不变量的**故意变更探测器**）。
    #
    # ① `run_cpml_absorber_smoke.py`（G11 真 PML）：CFS-PML（Taflove §7.9）三参数
    #   剖面 κ/σ/α + ψ 卷积记忆变量（O(1) 存储/步）。单一定义处 `lda_solver/cpml.py`
    #   （自检 8/8），吸收核与时域门控测量仪 `lda_solver/fdtd_cpml.py`。
    #   判据 12 组（**21 条 ALL GREEN**）：① 物理区逐位不变 + 内边缘无阻抗跳变 ·
    #   ② 半格系数口径 |b_h − mean(b_e)| = 6.99e-5 > 0（防退化）· ③ **仪器灵敏度**
    #   （n_abs=0 ⇒ Γ = 1.0000 全反射 ⇒ 测量仪不是「恒小」的假仪器）·
    #   ④/⑥ 回反射**机器可证下降**：同层厚（n_abs=40）对照既有 ∇-海绵 ——
    #   **2D 1.1117e-01 → 1.4260e-04（779.6×）· 3D 2.1711e-02 → 1.4247e-04（152.4×）**，
    #   2D x/y 轴 + 3D x/y/z 三轴全覆盖 · ⑦ **判据 D**（CPML 特殊性：σ_opt ∝ 1/L
    #   ⇒ 回反射**与层厚无关**是设计目标 ⇒ 必须**显式固定 σ_max 再扫层厚**）
    #   实测 n_abs=[10,20,40] ⇒ **6.862e-01 → 1.443e-03 → 1.426e-04 严格单调** ·
    #   ⑧ 对照器（∇-海绵）序列**如实登记** 5.472e-01 → 3.360e-01 → 1.112e-01
    #   ——⚠️ 本轮**证伪**了「海绵无判据 D」的先验（它**也**严格单调）⇒ 只对 CPML
    #   声称判据 D，海绵如实登记，**不冒充** · ⑨ **传播子零改动**（回波到达前
    #   CPML 与海绵波形差 ≤ 1e-12×入射峰；实测 dim2 4.7e-14 / dim3 8.6e-15）
    #   · ⑩ **结构零影响**（`fdtd2d.py`/`fdtd3d.py` 源码不含 `cpml` ⇒ 未接线）
    #   · ⑪ 既有默认签名 12 项不变 · ⑫ 零 LLM/零网络（扫**登记数据**不扫源码）。
    #   实测 **17.5s**（单进程）· 纯 numpy、无 torch/numba/meep ⇒ 亚 20s 级，按准入
    #   准则无权豁免。**故意不入 `_BUILTIN_TIMEOUT_OVERRIDE`**：实测 17.5s ≪ 默认
    #   300s（**17.1×** 余量，远超 ≥3× 目标与 ≥2× 硬闸）；按 v0.9.129 T1.2 先例
    #   （小项手补预算行只制造审计噪声，且把 `core_smokes_at_measurement` 半拉子
    #   刷新）⇒ 走全局默认兜底。
    # 🔴 D-146（2026-09-29 盲区清偿）：本条**已按默认预算语义登记 300s**（仅可见化 · 不手调）；上文「不入覆盖表 / 走全局默认兜底」为历史口径。
    #
    # ② `run_polygon_voxel_smoke.py`（G16 任意几何）：`voxel_field.py` 新增
    #   `LayoutPolygon` + `rasterize_polygon`（even-odd 交叉数 + 亚格平均）+
    #   `voxelize_polygons`（ε 面积加权）。判据 9 组（**21 条 ALL GREEN**）：
    #   ①a 凹形 L 精确 7.0 · ①b 斜边三角形 · ①c 带孔（反向内环，孔心 0/环上 1）
    #   · ①d **自交弓形 even-odd 填充 = 8 而鞋带公式 = 0**（把「代数面积 ≠ 填充
    #   面积」钉成判据）· ② **判据 D**（曲线几何：subpixel 1/2/4/8 ⇒ 3.4507e-02 →
    #   9.6392e-03 → 3.4222e-03 → 1.8679e-03 严格单调降）· ③ 与既有矩形管线
    #   **逐位一致**（0° 对齐矩形，max|Δ| = 0）· ④a 取向无关 · ④b 旋转十二边形
    #   （12 角度 / 非矩形）细端（s=16/32/64）max 5.859e-04 < 5e-03 · ④c 旋转 45°
    #   矩形（一般位置）**整体**收敛 292.6× · ⑤ 畸形必 raise（5 类）+ 合法必过
    #   （反向护栏成对）· ⑥ 空集/ z 挤出 · ⑦ 亚格平均语义（内 1.0 / 外 0.0 /
    #   边界分数）+ ε 面积加权 · ⑧ 与 `voxelize_stack`（**已进 FDTD 链路**的退化
    #   路径）逐位一致 ⇒ 可直接进链路 · ⑨ 零 LLM/零网络。
    #   🔴 本轮**实测发现并在代码内登记**：「亚格量化相干」—— `subpixel=s` 的每格
    #   填充率是 s² 个采样点的**计数** ⇒ 固有量化台阶 1/s²；对**高对称斜边**（45°）
    #   每个边界格的量化误差**同号**（实测 8 个边界格误差全为 +0.0165）⇒ **相干
    #   叠加**成面积偏置、并使序列**非严格单调**（实测 s=1..128：6.250e-02 →
    #   3.125e-02 → 1.172e-02 → 1.074e-02 → 2.441e-04 → 5.310e-03 → 2.548e-03 →
    #   1.167e-03，收敛仅 ~1/s）；曲线/多角度几何的误差则在各角度间**互相抵消**
    #   ⇒ 序列光滑单调。**处置不是调松容差，而是换承担者**（判据 D 由曲线几何
    #   承担，斜边几何只声称「整体收敛 + 细端可达精度」并如实登记序列）。
    #   独立佐证实现语义正确（非算法缺陷）：**对称配置下精确到机器精度**（正十二
    #   边形中心置于格点角 ⇒ 面积误差 **1.8948e-16**）+ 单格 fraction 手算交叉核验
    #   （解析 0.2157 vs s=128 实测 0.2179）。对光子学的实际含义：45° 斜栅/斜波导
    #   的亚格平滑收敛最慢（~1/s），需更高 subpixel 才达同等精度。
    #   实测 **0.2s** · 纯 numpy ⇒ 无权豁免。**同样故意不入超时预算表**（0.2s ≪
    #   300s，1500× 余量）。
    "run_cpml_absorber_smoke.py",
    "run_polygon_voxel_smoke.py",
    # =====================================================================
    # 🔴 v0.9.134（P4 物理深度补齐 · G13 时域色散/各向异性/非线性 接线 · CI core 202->203）
    #
    # 规划出处：`LDA_internal_design_plan_2026-09-23.md` §5.5 G13 ——出口判据 verbatim：
    # **「时域色散/各向异性/非线性介质中 CW 传播常数 k 与解析 ε_r(ω) 一致；Kerr
    # 弱场退化线性、强场自相位调制；长程稳定」**。配一个驻留门禁，**只增不改**
    # 既有默认路径 ⇒ 既有锚数值零影响（下面的 ⑩ 结构守卫即该不变量的故意变更探测器）。
    #
    # `lda_solver/dispersive.py`（自检 ~430 行）：**独立 2D 全 Yee 内核**（自带
    # `run_2d`，每步由 `D` 经 `medium.step_E` 重算 `E`），不修改 `fdtd2d.py`/
    # `fdtd3d.py`。四类介质：① `ScalarMedium`（退化正确性基线）· ② `LorentzMedium`
    # （含 Drude 退化 w0=0；ADE 两步递归 Sullivan/Taflove，P^{n+1}=c1·P^n+c2·P^{n−1}
    # +c0·E^n，本征 E=(D−P^{n+1})/ε∞）· ③ `AnisotropicMedium`（对角 ε，E=ε⁻¹D，
    # 单轴双折射）· ④ `KerrMedium`（χ³ 瞬时，ε_eff=ε_lin+n2|E|²，自相位调制）。
    #
    # 判据 11 组（**ALL GREEN**）：① 标量 n=2 / Lorentz(ω<ω0) / Drude(ω,w0=0)
    # k_meas 与 ω·√Re ε_r 一致（<0.5%，网格色散之外；实测 0.07%–0.35%）·
    # ②a/②b 各向异性 Ey(√eps_y)/Ez(√eps_z) 一致 · ②c 双折射比 k_Ey/k_Ez=√(eps_y/
    # eps_z)（实测 1.5022≈1.5000）· ③a Kerr 弱场精确退化线性（rel<0.5%）· ③b
    # Kerr 强场显著偏离弱场（shift 0.19%>0.1% ⇒ 非线性项已激活）· ④ 稳定性
    # 长程 145 周期 max|E| 有界（0.71<10）· ⑩ 结构零影响（fdtd2d/3d 源码不含
    # dispersive ⇒ 未接线）· ⑪ 零 LLM/零网络（扫登记数据，含 kernel 溯源字段）。
    #
    # 🔴 关键工程结论（本轮实测坐实）：双探针相位测量**长基线（~3λ）比短基线（6 格）
    # 准**——短基线把残余驻波相位误差放大成 ~4% 假偏差，长基线平均掉 ⇒ 0.3% 量级；
    # 配强吸收 exp(−d·10)（E/H/D 全阻尼）杀驻波。相位解缠必须用「期望有符号相位」
    # 选 2π 分支（下游波 φ1−φ0=−k·d_prop，用错符号会令短基线虚高 ~2×）。FDTD
    # 内核本身正确性经多点相位拟合交叉验证（0.39%），前述误差是测量/求解器伪影
    # 而非网格色散（λ/40 理论误差仅 ~0.5%）。
    #
    # 🔴 护栏自证：**突变探针 `scripts/p4_g13_probe.py`（零源码突变、只 patch 运行时
    # `run_2d`）** 10/10 突变全部被对应判据捕获 + sha256 还原（无登记报告污染）：
    # M1 标量/M2 Lorentz/M3 Drude k 虚高 ⇒ ① 各子项；M4 Ey/M5 Ez k 虚高 ⇒ ②a/②b
    # + ②c 双折射连带漂移；M6 弱场 k 虚高 ⇒ ③a（③b 隔离仍过）；M7 强场非线性抹平
    # ⇒ ③b（③a 隔离仍过）；M8 稳定性 max|E| 虚标 100 ⇒ ④；M9 伪造含 dispersive 的
    # fdtd2d.py ⇒ ⑩；M10 登记数据注入网络 token ⇒ ⑪。证明每条判据**会响**且互相隔离。
    #
    # 实测 **1.9s** · 纯 numpy、无 torch/numba/meep/tidy3d ⇒ 亚 2s 级，按准入准则
    # 无权豁免，必须进 core。**故意不入 `_BUILTIN_TIMEOUT_OVERRIDE`**：实测 1.9s ≪
    # 默认 300s（**~158×** 余量，远超 ≥3× 目标与 ≥2× 硬闸）；走全局默认兜底
    # （同 v0.9.133 G11/G16「小项手补预算行只制造审计噪声」先例）。
    # 🔴 D-146（2026-09-29 盲区清偿）：本条**已按默认预算语义登记 300s**（仅可见化 · 不手调）；上文「不入覆盖表 / 走全局默认兜底」为历史口径。
    "run_dispersive_smoke.py",
    # =====================================================================
    # 🔴 v0.9.135（G12-H 全矢量本征模求解器 · H-field staggered + PML ·
    #   CI core 203->204）
    #
    # 规划出处：`G12_nedelec_findings.md` §三 ——G12 终审把「高对比度全矢量
    #   （消除 SOI +0.0276）」判为**未达成**，并明确**唯一有希望的下一步 =
    #   H-field 形式 ∇×(ε⁻¹∇×H)=k0²H + PML + 正确界面平均**（国际公认高对比度
    #   全矢量正解），需独立立项。本项即该立项的落地与**凭据守护**。
    #
    # 方法学（公开论文，非代码移植）：Fallahkhair, Li & Murphy, JLT 26(11)
    #   1423-1431 (2008), doi:10.1109/JLT.2008.923643 —— 解横磁分量 h=[Hx;Hy]，
    #   H 在格点 / E 在格心（staggered），用 ∇·(εH)=0 **代数消去 Hz** ⇒
    #   β² 本征问题（无 QEP、无奇异质量项）；ε 分段均匀且界面与网格线重合 ⇒
    #   H 连续、无 δ；PML = 复坐标拉伸。系数由论文方程在**各向同性极限下自行
    #   化简**，未 import/复制任何第三方实现（⑩ 红线段即该不变量的探测器）。
    #
    # 🔴 本轮**定位并修正的关键 bug**（留痕，防重犯）：自研 Axx/Ayy 系数块与
    #   参考实现逐位一致，但 **Axy/Ayx 交叉项 3 处符号错**（axyw 第2项、
    #   ayxn 第1项、ayxs 第2项）。诊断路径：monkeypatch `eigs` 捕获参考实现的
    #   A 矩阵 → 逐元素 diff（`g12h_diff.py`）⇒ Axx 差异 nnz=0、Ayy 仅浮点、
    #   **Axy nnz=22 / Ayx nnz=23 / max|Δ|=31.7176**。该 31.7176 有**解析解释**：
    #   在 E1=E4、E2=E3 的界面上，错误的 `(E2−E1)` 与正确的 `(E4−E3)` 恰好
    #   反号 ⇒ axyw **恒为 0**，而真值 −31.7176 ⇒ Δ=+31.7176（逐位吻合）。
    #   修正后 max|Δ| = **5.7e-14**（浮点级），全块对齐。
    #
    # 判据 13 条（**ALL PASS**）：
    #   ① 自检锚全 PASS（9/9：闭式均匀极限×3 + 边界律×2 + A级实证锚 +
    #      低对比度退化 + 回归锁 + 网格收敛）
    #   ② **闭式均匀极限精确到 1e-13**：`max β² = k0²n² − 2λ1`,
    #      `λ1 = (2−2cos(π/(M+1)))/h²`，**M = 节点数 = 单元数+1**（🔴 易错：
    #      写成单元数差 1 ⇒ 实测差 3.7e-1；本判据就是该口径的钉子），tol 1e-8
    #   ③ 高对比度回归锁：全矢量 SOI 600×220 TE0 = **2.570410**（Δ=−2.5e-7）
    #   ④ 反自证桩：baseline |Δ| 非零（≡0 即假独立）
    #   ⑤ **方法差非零**（全矢量 2.570410 vs 半矢量 2.594456，差 0.0240 > 1.5e-2）
    #      —— 证明是**新方法**而非复制半矢量
    #   ⑥ **半矢量模型偏置复现**：对齐网格（0.11/0.01 整数）h=0.010 ⇒
    #      Δ(FDE)=**+0.0285**（= 文档里的 +0.0276）
    #   ⑦ **半矢量加密更差**：h=0.0055 ⇒ Δ=+0.0316 **≥** h=0.010 的 +0.0285
    #      ⇒ 机器证明该偏置是**约束模型误差（E_y≡0）**而非离散误差
    #      🔴 附带订正（诚实边界）：半矢量**生产档 H_GRID=0.015 给 2.560384**
    #      （看似最准）实为**几何 snap 巧合** —— 0.11/0.015=7.33 非整数 ⇒ 半厚
    #      被 snap 到 0.105（真值 0.11）⇒ 尺寸误差 ~−0.029 恰好抵消 +0.028 模型
    #      偏置。该巧合随尺寸/波长即翻车，**不构成精度** ⇒ 本项把它钉成
    #      「加密必须变差」的判据，防止有人拿 2.560384 当「半矢量已经够好」的证据。
    #   ⑧ **全矢量消除偏置**：|Δ(FDE)| = 0.0044 ≤ 5e-3 且 ≤ 1/5 半矢量偏置
    #      （改善 **6.5×**）。⚠️ FDE 2.566 是**仿真值**（商业求解器），按本仓铁律
    #      **不作 golden** ⇒ 本判据是**相对对标**（全矢量比半矢量更接近），
    #      不是绝对正确性声明。
    #   ⑨ 低对比度退化：SiN 1.2×0.3 全矢量 1.597882 vs 半矢量 1.600320
    #      （Δ=−2.44e-3 ≤ 3e-3）⇒ 低对比度两法一致（半矢量误差 ≲1e-3）
    #   ⑩ 红线守卫：生产模块 **import 行**不得出现任何第三方求解器
    #      （modesolver/gdsfactory/meep/tidy3d/lumapi/femwell/sax/EMpy/pyGDM）
    #   ⑪/⑫ 判据窗口双向不退化：n_core ±5% ⇒ 信号 0.1844 / 0.1810 ≫ tol 2e-3
    #      （92× / 90× 余量）⇒ tol 没放水到什么都抓不住
    #   ⑬ 网格收敛：h=0.010→0.005 Δ=4.9e-4 ≤ 2e-3（**加密趋稳**，与半矢量的
    #      「加密变差」形成机器可读的对照）
    #
    # 🔴 口径澄清（订正旧记录）：旧记录写「SiN 1.2×0.3 目标 n_eff = 1.967」——
    #   那是 **n_g（群折射率）**，不是 n_eff。真值：**n_eff ≈ 1.598**（本模块
    #   1.597882 / 半矢量 1.600320 / 参考实现 1.597884），**n_g ≈ 1.9666**（实测）。
    #   二者差 0.37 属正常量级（低限制 + 材料色散），把 n_g 当 n_eff 会误判成
    #   「求解器偏差 −0.37」。
    #
    # 实测 **106s**（含 3 次 SiN n_g 三点差分 + 2 次网格收敛 + 2 次反向扰动）
    #   · 纯 numpy/scipy（ARPACK shift-invert + SuperLU），无 torch/numba/meep
    #   ⇒ 按准入准则**无权豁免**，必须进 core。**配显式预算 400s（3.77×）**：
    #   106s 对默认 300s 仅 2.83× < 3× 余量目标 ⇒ 按「余量底线 ≥3×」并**对齐
    #   同族先例**（`run_semivec_mode_smoke.py` 400s）取 400s。
    "run_full_vector_mode_smoke.py",
    #
    # ---- P6 · T6.1 光域 Pareto（v0.9.139 · 系统级 / 计算架构）----
    # 判据 35 条（A–K）：契约披露 / 结构算术独立重算 / **U1 真函数面积交叉核验**
    #   / 物理单调性（含「K 只买面积、不买网格内 IL」）/ Pareto 支配结构
    #   / 反向护栏（放宽损耗·收紧面积 ⇒ 面必动）/ 能效守卫（必 raise + 合法必过）
    #   / 输入域 / 结论钉死 / 判据有效性自证。
    # 🔴 零能效数字（与 cpo_engines:26 · golden_product_benchmarks:941 同源拒绝）。
    # 突变探针 `scripts/p6_probe.py` **7/7 会响**（含全局 no-op 守卫）。
    # 实测耗时 ~7s（远低于默认 300s）⇒ 不进 `_BUILTIN_TIMEOUT_OVERRIDE`（无需预算行）。
    # 🔴 D-146（2026-09-29 盲区清偿）：本条**已按默认预算语义登记 300s**（仅可见化 · 不手调）；上文「不入覆盖表 / 走全局默认兜底」为历史口径。
    "run_optical_pareto_smoke.py",
    #
    # ---- P6 · T6.4 EIC 行为级（v0.9.139 · 系统级 / 计算架构 · U11）----
    # 判据 44 条（A–K）：行为级契约披露（7 键）/ 闭式 ↔ RK4 独立重算 / VπL 口径与
    #   mesh_pnr 同源 / DAC 量化步进 / TIA 单极点带宽 / 输入域 / **零能效·功耗守卫**
    #   （必 raise + 合法必过，共享表为单一真值来源）/ 结论钉死 / 判据有效性自证。
    # 🔴 只到行为级，**不碰晶体管级**（DAC/ADC/SerDes/DSP/BER 全在红线外）。
    # 🔴 **B452 锚的门禁**（驱动器一阶 RC 阶跃充电；账本 469→470）。
    # 突变探针 `scripts/t64_probe.py` **8/8 会响**（含**跨文件** T8：清空共享令牌表
    #   ⇒ 证明能效守卫是单一真值来源）。
    # 实测耗时 0.26s（纯标准库 · 远低于默认 300s）⇒ 不进 `_BUILTIN_TIMEOUT_OVERRIDE`。
    # 🔴 D-146（2026-09-29 盲区清偿）：本条**已按默认预算语义登记 300s**（仅可见化 · 不手调）；上文「不入覆盖表 / 走全局默认兜底」为历史口径。
    "run_eic_behavioral_smoke.py",
    #
    # ---- P6 · T6.2 WDM 信道规划（v0.9.139 · 系统级 / 计算架构 · U2）----
    # 判据 38 条（A–G）：披露/同源常数 · 闭式**独立重算**（FSR 两条路径 × 洛伦兹手算 × 反解往返
    #   × 与 U4 的 ratio=0.2 等价性）· **两路交叉验证**（闭式 vs 严格耦模式，差不得恒 0）·
    #   逐档 m 独立复算 · 反向护栏（过小 m/过宽 FWHM 必红）· 输入域双向 · **口径澄清**
    #   （FSR/Δλ 字面口径恒满足 ⇒ 不构成约束）。
    # 🔴 **K 提升 4 → 8**（默认波长数）；`m_ring` 由 min(默认 30, FSR 余量反解) 自动求解。
    # 突变探针 `scripts/t62_probe.py` **11/11 会响**（含 M7 折返、M10 λ₀ 建环血案复刻）。
    # 实测耗时 ~2s ⇒ 不进 `_BUILTIN_TIMEOUT_OVERRIDE`。
    # 🔴 D-146（2026-09-29 盲区清偿）：本条**已按默认预算语义登记 300s**（仅可见化 · 不手调）；上文「不入覆盖表 / 走全局默认兜底」为历史口径。
    "run_wdm_channel_plan_smoke.py",
    #
    # ---- P6 · T6.3 网格瓦片化（v0.9.139 · 系统级 / 计算架构 · U9）----
    # 判据 34 条（A–H）：披露/同源常数 · 真实 P&R+GDS+寄生（逐档保真度 1.0/DRC/LVS）·
    #   **D1 路径独立复算 L_bus** · 单布局模式强制（两模式差随档增，N=16 实测 7.0957×）·
    #   逐档 D1/D2/P3 闭式自洽与独立重算 · **无陈旧复用**（档间常量指纹互异 + 固定 N 的每 N
    #   损耗随档严格单调）· 口径澄清（N 天花板**几乎与档无关**，如实登记不美化）· 输入域。
    # 🔴 解锁「瓦片档」参数化：`TILE_TIERS = (4, 8, 16, 32)`，每档用自己的几何重跑三预算。
    # 突变探针 `scripts/t63_probe.py` **12/12 会响**（含 M8 天花板不复算、M9 指纹退化）。
    # 实测耗时 ~1s ⇒ 不进 `_BUILTIN_TIMEOUT_OVERRIDE`。
    # 🔴 D-146（2026-09-29 盲区清偿）：本条**已按默认预算语义登记 300s**（仅可见化 · 不手调）；上文「不入覆盖表 / 走全局默认兜底」为历史口径。
    "run_mesh_tiling_smoke.py",
    #
    # ---- P6+ · DMM 设计能力成熟度打分表（v0.9.140 · 把规划 M2 闸门机器化）----
    # 判据 A–H：表完整性 · **逐行事实核验**（模块/入口符号/门禁登记/反向证据/证据门禁）·
    #   级别自洽（audit 零违规）· D4 三要素（G4 硬开 · 单命令链 · 准入表内）·
    #   **反向下调**（伪造准入 kind / 假门禁名 / 假模块名 / 假证据门禁 / 断反向证据 ⇒ 级别必降）·
    #   合法必过（gate: M2 = D4 ≥3）· 文档同步（`docs/design_maturity_model.md` ≡ 重新生成）·
    #   红线（scorecard 源码零 LLM 引用、零网络）。
    # 🔴 本门禁把此前**只存在于规划文字里**的 DMM 打分表变成常驻判据：
    #   级别由 `lda_harness/dmm_scorecard.py` **从事实推导**（当前 25 能力 · D3 22 · **D4 3**）。
    # 突变探针 `scripts/dmm_probe.py` **9/9 会响**（含 M7 去掉事实门控 ⇒ 审计必红）。
    # 实测耗时 ~0.6s（只读文件 + 无重依赖）⇒ 不进 `_BUILTIN_TIMEOUT_OVERRIDE`。
    # 🔴 D-146（2026-09-29 盲区清偿）：本条**已按默认预算语义登记 300s**（仅可见化 · 不手调）；上文「不入覆盖表 / 走全局默认兜底」为历史口径。
    "run_dmm_scorecard_smoke.py",
    # 🔴 光计算征程 M2（v0.9.145 征程线 · 2026-09-30）：把平台从「能算」推向「算得准」——
    #   相位量化（相移器有限比特分辨率模型）/ 相位标定闭环（Vπ·L + π/2 探针反估回收 Vπ 增益误差）/
    #   非线性激活（检测后电子/光电域 relu/sigmoid/tanh）/ 端到端计算精度锚（两层网络光学 MVM→探测
    #   →激活 vs numpy 参考，全精度逐位一致、量化/标定误差致退化、标定闭环回收）。纯 numpy 亚秒级、
    #   零 A 级/Meep/Tidy3D、LLM 不进判决路径。每条判据带反向可证伪。CI core 232→233。
    "run_photonic_compute_m2_smoke.py",
    # 🔴 光计算征程 M3（v0.9.145 征程线 · 2026-09-30）：把平台从「算得准」推向「能设计完整光计算芯片
    #   （光核 + 电子接口）」—— 复用既有 eic_behavioral（per-MZI 一阶 RC 驱动 + 单极点 TIA 行为级）与光计算核，
    #   接成**光电协同闭环**：① DAC→驱动→相移器→光网格→PD→TIA 全程 co-sim（带 DAC 量化 / Vπ 失配损伤）；
    #   ② 基于 DAC 下发 + TIA 读回的**闭环标定（控制环）**反估真实 Vπ 并回收精度。纯 numpy 亚秒级、零 A 级/Meep/
    #   Tidy3D、T1 行为级（非 ORACLE）、零能效数字。每条判据带反向可证伪。CI core 233→234。
    "run_photonic_compute_m3_smoke.py",
    # 🔴 光计算征程 M4（v0.9.145 征程线 · 2026-09-30）：把平台从「能设计小芯片」推向「能设计达到
    #   国际规模的张量核」—— 规模可扩展性压力测试 + 阵列化 tiling 架构分析。补平台既往缺的「规模盲
    #   保真度（网格酉保真度 1−F≈(σ/2)√((N−1)/N)，随 N 次线性不塌缩）」+ tiling（局部标定环降噪收益
    #   + 块间交叉开关路由损耗代价）验证；复用 M3 EO 链路跑到 N=256 证明全光电流水线随规模仍准。C 级自主、
    #   零能效数字、每条判据带反向可证伪（规模盲判定可反向证伪）。CI core 234→235。
    "run_photonic_compute_m4_smoke.py",
    # 🔴 光计算征程 M5（v0.9.145 征程线 · 2026-09-30）：把平台能力**对标到国际公开基准**——
    #   用 A 级公开来源（Nature/Science/AIP/MIT News/厂商）登记的产业界光计算 landmark，对照 LDA 已验证的
    #   设计&验证能力，给出**诚实的达国际水平口径**。核心纪律：LDA 是设计&验证工具链（非流片芯片），
    #   **不报任何 fabricated TOPS/W**，按「架构族（MZI mesh，与 MIT 学术 lineage 同族）+ 设计质量方法论
    #   （scale-blind 保真 / 闭环标定 / tiling 增益）」比较。复用 M4 scale-blind、零能效数字、每条判据
    #   带反向可证伪（注入 fabricated 能效/尺度盲塌缩必红）。CI core 235→236。
    "run_photonic_compute_m5_smoke.py",
    # 🔴 光计算案例卡 WebUI 门禁（M5 收尾 · 2026-09-30）：守 /api/pchip_demo 只读案例卡的诚实边界
    #   （verdict 恒 DESIGN_SIGNOFF / 不报 fabricated 能效 / 规模按设计容量解读），含突变探针（破坏诚实
    #   边界必红）。与 qchip_case 体例对齐（光计算案例卡独立 smoke）。CI core 236→237。
    "run_pchip_case_smoke.py",
    # 🔴 电子计算征程 E1（2026-09-30 · 新征程「再启新征程」）：用平台亲手设计电子计算芯片，
    # 路线=模拟计算核(MVM 交叉阵列，电子版「光子 MZI 网格」)。E1 基座逼出平台两块短板——
    # 此前**无晶体管级模型 / 无电路仿真器**（spice_netlist 只生成网表不仿真）。本门禁验 mosfet
    # 长沟道平方律 + MNA 电路仿真器(DC/瞬态/AC) + 最小模拟计算单元(反相求和 MAC/NMOS 饱和偏置)，
    # 含 3 道突变探针（破坏 golden/模型/stamp 必红）+ 还原完整性。CI core 237→238。
    "run_ecore_e1_smoke.py",
    # 🔴 电子计算征程 E2（2026-09-30 · 新征程）：把 E1 的「反相求和 MAC」扩成
    # **参数化 N×M 模拟 MVM 交叉阵列**（电子版「光子 MZI 网格」）。两条验证路径：
    # amp='ideal'（VCVS TIA，golden=-rf·W@x，规模可扩 8×8+）/ amp='transistor'（NMOS
    # 三极管区作压控电阻，真正吃 E1 的 MOSFET 模型）；另含晶体管级 OTA 开环增益表征。
    # 含 3 道突变探针（破坏 golden/模型/电阻 stamp 必红）+ 还原完整性。CI core 238→239。
    "run_ecore_e2_smoke.py",
    # 🔴 电子计算征程 E3（2026-09-30 · 新征程）：把 E2 的 MVM 阵列接成**完整矩阵运算数据通路**
    # ——数字→DAC(量化)→交叉阵列(参考列法承载带符号权重)→ADC(量化)→数字；支持多层级联(MLP+ReLU)
    # 与分块(tiling)。端到端正确性 vs 全精度数字 golden（量化界内、随位数单调下降）。含 3 道突变
    # 探针（破坏 golden/量化器/交叉阵列 solve 必红）+ 还原完整性。CI core 239→240。
    "run_ecore_e3_smoke.py",
    # 🔴 电子计算征程 E4（2026-09-30 · 新征程）：把 E3 数据通路**推到大规模**（至 256×256=65536
    # 突触）并与公开模拟加速器 landmark**诚实对标**。核心纪律：LDA 是设计&验证工具链（非流片芯片）
    # ⇒ 不报 TOPS/TOPS-W；landmark 照录公开来源(A级·未验证)；只在同族维度对标。规模律：相对误差有界
    # (≈1/2^bits)、绝对误差 ∝N。含 3 道突变探针（破坏 golden / 注入 fabricated 指标 / 破坏 landmark
    # 登记 必红）+ 还原完整性。CI core 240→241。
    "run_ecore_e4_smoke.py",
    # 🔴 电子计算征程 E5（2026-09-30 · 新征程收官）：**平台能力硬化**——把 E1~E4 逼出的平台能力
    # 固化为机器可读清单（`ECORE_CAPABILITY_MANIFEST`·单一真源）+ 常驻守护门禁。守的是"能力面整体"：
    # ① 正向完备（清单每条⇒模块可导入+符号齐备）② **反向完备**（ecore 每模块⇒必须登记，防隐身模块）
    # ③ guard 文件真实存在 ④ ECORE_DISCLOSURE 含 e1~e5 scope ⑤ 诚实边界（无 TOPS/TOPS-W）。
    # 含 3 道突变探针（符号损坏/注入 fabricated 指标/移除模块登记 必红）+ 还原完整性。CI core 241→242。
    "run_ecore_capability_guard_smoke.py",
    # 🔴 S2 Liberty 子集解析器门禁（D-248 · B2/S2）：把公开 PDK 的 `.lib` 读进来，让 S1 统一数据模型的
    # Pin.direction / TimingArc 有「往哪儿填」的来源。守三件：① 逐 cell 逐字段字节级往返双射（含 NLDM
    # 矩阵）② 未知语法必报错（define/type/表达式值/顶层非 library/未闭合/非法字符 带行号，绝不静默）
    # ③ 零数据丢失不变量（3 cell/8 pin/4 timing/1 template 守恒）+ to_model 适配器（极性/cap_ff pf→ff/
    # NLDM 表）。纯标准库 · 实测上界 <1s。CI core 393→394。
    "run_ecore_s2_smoke.py",
    # 🔴 S3 LEF 子集解析器门禁（B2/S3 · 几何落地）：把公开 PDK 的 `.lef` 库几何（MACRO 的 PORT/OBS
    # 矩形、SIZE）逐字段读进 S1 统一模型 CellView。守四件：① 字节级往返双射（serialize(reparse(
    # serialize))==serialize）+ 幂等 ② 零数据丢失不变量（2 macro/5 pin/6 rect/9 顶层语句 守恒）
    # ③ 未知语法必报错（未闭合/顶层非LIBRARY END/缺;/END名错配/RECT参数量错或反向/SIZE格式错 带行号）
    # ④ to_model 适配器精确几何反向探针。纯标准库 · 实测上界 <30s。CI core +4（S3 数字子集）。
    "run_ecore_s3_smoke.py",
    # 🔴 S4 结构级 Verilog 子集解析器门禁（B2/S3 · 门级网表入口）：把 ISCAS/EPFL 门级网表读进
    # dsynth.Netlist（与 drtl RTL 子集分工，汇合点同为 dsynth.Netlist）。守四件：① 字节级往返双射
    # （门按名排序吐回）+ 幂等 ② 零数据丢失不变量（门实例/网名集合守恒）③ 未知语法必报错（未闭合/
    # 非法原语/升序向量/输出当输入/缺; 带位置）④ to_model 适配器 + 链路咬合（parse 输出被 dplac.place
    # 直接消费）。纯标准库 · 实测上界 <30s。
    "run_ecore_s4_smoke.py",
    # 🔴 S5 DEF 子集解析器门禁（B2/S3 · 布局布线结果）：引用 LEF MACRO 名的「一次具体布局布线」结果
    # 读进 S1 Layout（实例落点 + 布线走线 → Rect）。守四件：① 字节级往返双射（实例/网按名排序）+ 幂等
    # ② 零数据丢失不变量（实例/网/终端/落点守恒）③ 未知语法必报错（未闭合/缺朝向/未声明MACRO/坐标错
    # 带位置）④ to_model 适配器（实例几何逐字来自 LEF）。纯标准库 · 实测上界 <30s。
    "run_ecore_s5_smoke.py",
    # 🔴 B3 数字链干线门禁（S3→B3）：把 S3 结构级 Verilog 子集直接喂进现状数字链（dverilog.parse →
    # dsynth.Netlist → dplac.place → ddetail.detail_route → ddrc_lvs），跑通 ISCAS-85 c17，每段显式断言
    # 「吃的是上一段的输出」（place 覆盖每颗门 / route 覆盖每条网 / drc-lvs 如实报告，claimable=False
    # 不伪造 clean）。fail-closed：空输入直接报错。纯标准库 · 实测上界 <120s。
    "run_ecore_s6_smoke.py",
    # 🔴 B4 对拍框架门禁（S4 · 逐项差异表 + 归因 + 可复现）：面积/线长/WNS 三行差异表，
    # 每行必须「超界/未超界（三态 true/false/null）+ 闭式词表归因」；禁用「参考工具如此」式借口（P5）；
    # 可复现 = 同进程两次 + 跨进程 × 两个 PYTHONHASHSEED 三种口径 digest 一致；参考工具缺席时只降级
    # 为同定义自检、绝不冒充外部对拍（P1/P3）。纯标准库 · 实测上界 <30s。
    "run_ecore_s7_smoke.py",
    # 🔴 基础复用度量门禁（S5 · R1/R2/R3 机核）：零入度占比/入度中位/新模块下游三项冻结上限，
    # 新增孤岛必红；R3 债务表精确契约（缩小须同步删表）；白名单双向完备 + 理由非空；
    # 含人造图自证度量口径 + 两条反向探针。纯标准库 · 实测上界 <30s。
    "run_ecore_reuse_metrics_smoke.py",
    # S8 网覆盖完备门禁（v0.9.374）：每条网必须有归类（布了/端口未布/布失败）· 实测 ~0.5s
    "run_ecore_s8_smoke.py",
    # S9 主链 LVS 适配器门禁（v0.9.375）：4 元组→2 元组、作用域随结论、三向反向 · 实测 ~0.6s
    "run_ecore_s9_smoke.py",
    # S10 单端点网三分类门禁（v0.9.379）：真端口 6 vs 悬空网 1（c17 的 n10）——
    # 「补端口就全布通」是误判，悬空网只能改网表；端口判定只以网表为准（禁硬编码网名），
    # 旧义 `skipped_port` 不许偷改，且 claimable 不许被顺手放宽。纯标准库 · 实测 ~0.1s
    "run_ecore_s10_smoke.py",
    # S11 pad 落点负结果门禁（v0.9.380）：加 pad 后端口网 1→4 但内部网 3→1 ⇒ 净 +1，
    # 面积 ×1.806 ⇒ **负收益、默认不启用**；默认路径须逐位不变（回归轴），改善会红。
    # 纯标准库 · 实测 ~0.4s
    "run_ecore_s11_smoke.py",
    # S12 M1 出口判据改口径（v0.9.381）：已布网干净 + **未布网逐条枚举归因** + 布通率披露。
    # 旧判据「全芯片干净」在本拓扑下不可达（6 端口网 + 1 悬空网）⇒ 改成「必须归因」，
    # 归因不全/原因越界即红；claimable 未放宽。纯标准库 · 实测 ~0.1s
    "run_ecore_s12_smoke.py",
    # S13 B1 四项零风险判据（v0.9.384）：c17 拓扑机核（对照 ISCAS-85 公开定义，差异双向登记）
    # + K0 完备性（EM 缺 T/Ea/n）+ K2 独立性（本地调用闭包交集 + 毒化探针）+ 面积交叉分段
    # （四段算术 vs DEF DIEAREA 文本）。硬条件=产品数字逐位不变。纯标准库 · 实测 ~0.31s
    "run_ecore_s13_smoke.py",
    # MEM1 对外声明门禁（v0.9.420）：闭式核对三态 + 物料禁语/通式回算 + 三处 fail-closed。
    # 30 判据（14 判据 + 14 突变探针 + 2 还原）；纯标准库 · 实测 <1s · claimable=False。
    "run_ecore_m1_smoke.py",
    # MEM2 结构变换 + 代理核对门禁（v0.9.422）：dft 穷举等价/移位守恒 + dproxy 三族退化守恒。
    # 23 判据（含反例与护栏）；纯标准库 · 实测 <1s · claimable=False。
    "run_ecore_m2_smoke.py",
    # MEM3 边界声明总线门禁（v0.9.423）：46 边界 + 11 已结算机器可读清单 +
    # 3 条真破坏反向探针（删边界/偷改状态/编造 why）；10 判据 · 实测 <1s · claimable=False。
    "run_mem3_smoke.py",
    # 🔴 电子计算芯片案例卡 WebUI 门禁（E 征程收官 · D-155）：守 /api/ecore_demo 只读案例卡的诚实边界
    # （verdict 恒 DESIGN_VERIFIED / 不报 fabricated 能效 TOPS-TOPS-W / 规模按「可建模可验证容量」解读 /
    # landmark 仅背景坐标），跨源一致性（模块↔API 参考↔routes），含突变探针（破坏诚实边界/清空 landmark
    # 必红）。与 qchip/schip/pchip 案例卡体例对齐。CI core 242→243。
    "run_ecore_case_smoke.py",
    # 🔴 电子计算征程 E6（2026-09-30 · 新征程第二段「逼近国际水平」· 主攻方向=版图与签核链）：
    # 让电子征程**第一次能出真 GDS**——电子版图层栈（DIFF/POLY/CONT/M1/VIA1/M2 + 层语义谓词
    # 「同层 signal 相交判短 / 异层介质隔离」+ 设计规则）+ 1T 交叉阵列版图 P&R（节距闭式 +
    # AREF 层次化）+ 几何 DRC（线宽/间距/接触孔包围/面积）+ 段感知 LVS（连通分量/短路/悬空桥/
    # 晶体管数/W-L **几何回提**）+ 真 GDSII 出口。吃狗粮闭环：版图回提 W/L → E1 MOSFET 模型
    # 偏置电流（版图↔电路同口径）。含 4 道突变探针（抬限值/篡足迹闭式/篡 W-L 回提/退回旧 bbox
    # 必红）+ 还原完整性。CI core 243→244。
    "run_ecore_e6_smoke.py",
    # 🔴 电子计算征程 E7（2026-09-30 · 第二段 · 主攻=寄生提取与后仿）：把 E1–E6 的**理想互连**
    # 假设换成**有阻互连**——从 E6 版图几何按**教科书闭式**提 RC（R=ρL/(Wt)≡R□·L/W · C=ε₀ε_r·W/d），
    # 注入 E1 的 MNA 求解器做**后仿**（行线/列线分段 R 梯 + 交叉点电导），量化两类**随规模放大**的
    # 架构约束：**IR drop**（行线累积欧姆压降 ⇒ 相对误差超线性增，N=4→0.42% / N=16→8.1% / N=32→27%）
    # 与 **sneak path**（half-select 浮空方案下的旁路电流；仅选通单元时精确为 0，比例随 N 增）。
    # 闭式 golden：R=0 网络 ≡ 解析 I_j=Σg_ij·V_i（精确）；Elmore 延迟 → RC/2。吃狗粮：交叉点电导
    # 与 E2 晶体管模型同口径、几何与 E6 版图同口径。含 4 道突变探针（篡 R 闭式/把寄生成零/篡 golden/
    # 杀旁路电流 必红）+ 还原完整性。CI core 244→245。
    "run_ecore_e7_smoke.py",
    # 🔴 电子计算征程 E8（2026-09-30 · 第二段第 3 段 · 主攻=非理想/失配/噪声）：给 E1–E7 的**确定性
    # 标称器件**补上真实硅片三类非理想——**器件失配**（Pelgrom σ_ΔVth=A_VT/√(W·L)）· **温度**
    # （Vth 线性漂移 + 迁移率 (T/T0)^m + 片内列热梯度）· **噪声**（热 4kTγg_m + 闪烁 K_f/(C_ox·WL·f)）。
    # 失配 **Monte Carlo** 出输出误差分布，自证统计律 **σ_rel ∝ 1/√N**（求和平均律）；量化**校准层级**
    # L0 原始 / L1 列增益（消列系统项，特异性判据：L0 抬升而 L1 不变）/ L2 逐单元（受测量噪声 σ_est 限制）。
    # 含 4 道突变探针（篡 Pelgrom / 关失配 / 温度系数归零 / 消列系统项 必红）+ 还原完整性。CI core 245→246。
    "run_ecore_e8_smoke.py",
    # 🔴 电子计算征程 E9（2026-09-30 · 第二段第 4 段 · 主攻=规模压力 + 诚实对标）：E6 的 crossbar_array
    # **物化** N²·7+2N 个几何对象、E7 的稠密 MNA 未知量 ~2NM ⇒ 都只到 N≈32。E9 换 **O(N) 算法**：
    # 版图 = cell+AREF **层次化**（不物化 N²，1024² 仅 86.6 KB / 压缩比 3571×）；后仿 = 行线 IR drop
    # 的**一维三对角 Thomas**（O(N)，可上 N=1024+），并**对拍** E7 的 2D 稠密 MNA（最坏列口径 · rel<1e-9）。
    # 三重规模律：IR drop 超线性（16²→1024²：3.75%→95.6%）· 面积 ∝N² · 失配 σ ∝1/√N · Elmore ∝N²；
    # 按误差预算反解**可及规模上界**（10%→N≤26 · 5%→N≤18 · 1%→N≤8）⇒ 被动单端行线驱动的 IR-drop 是硬天花板。
    # 同族维度诚实对标（landmark 照录·verified=False · 无 TOPS 自夸）+ 4 道突变探针 + 还原。CI core 246→247。
    "run_ecore_e9_smoke.py",
    # E11-a 红线口径防漂移门禁（D-161）：平台红线已于 2026-09-11 §八§九 + 09-23 拍板为**分层口径**
    # （器件级 T1 已解锁 / T2 永久锁）；ecore 曾把「本包主动限定在电路级」误述为「红线只允许到电路级」
    # ⇒ 全仓订正 + 本门禁机器化（A 零残留 · B 披露必含分层 · C 活文档同步 · D 4 道突变探针）。CI core 247→248。
    "run_ecore_redline_scope_smoke.py",
    # E11-c 电子计算征程器件级内核桥门禁（D-163）：MOSCAP 1D 自洽泊松（lda_solver/mos_1d）
    # ⟷ 教科书闭式交叉验证（V_th 与 Q_s 跨点 · 量纲桥 · 参数自洽性显式报告）；19 判据 + 5 突变探针
    # （含「候选标 ORACLE 必 raise」与「NmosParams 默认值被改必红」）。CI core 248→249。
    "run_ecore_e11_smoke.py",
    # E11-d 电子计算征程器件级模型失效边界门禁（D-164）：数值窗口实测复现 + 物理窗口（文献）分离
    # + 缺口量化 + 网格依赖性；19 判据 + 6 突变探针（含「文献项被标 LDA 自算必红」诚实护栏）。
    # CI core 249→250。
    "run_ecore_e11d_smoke.py",
    # E12（D-166…D-168）· 2D MOS 求解器（短沟道效应：roll-off / DIBL 由 2D 数值解涌现
    # —— 把 E11-d 登记为「算不了」的那一格补上）+ 6 条突变探针 + 能力闭合表。
    "run_ecore_e12_smoke.py",
    # E13（D-170…D-172）· 2D MOS 漂移扩散输运（Si-only SG 连续性 + Gummel ⇒ I–V /
    # 亚阈值摆幅）—— 把 E12 的 G-K「不含输运 ⇒ 不产 I-V」关掉 + 5 条突变探针。
    "run_ecore_e13_smoke.py",
    # E14（D-174…D-176）· **真 DAC / ADC / 行驱动外设**（R-2R + NMOS 开关 / SAR + CDAC
    # 电荷重分配 / 行驱动 R_oc 耦合规模律 / 端到端系统链）—— 把「设计链」补成「系统链」+
    # 6 条突变探针；并**登记** `mna.vcvs` 极性与 docstring 相反的平台缺陷。
    "run_ecore_e14_smoke.py",
    "run_ecore_e15_smoke.py",
    # E16（D-181…D-183）· **权重编程通路**（写-校验 · G-4 写入噪声地板 σ_p/√(α(2−α)) ·
    # G-5 漂移与重校准间隔 · 良率 (1−p)^N · 差分对 · 接 E15 误差预算链）——
    # 补上「权重怎么写进去」这一此前完全不存在的一环 + 6 条突变探针；
    # 🔴 保护性约束：`budget.collect_terms(include_programming=…)` **默认 False**
    #    ⇒ E15 已发布数字逐位不变（探针 C5 专守此线）。
    "run_ecore_e16_smoke.py",
    # E17 电子计算征程 时序 / 时钟预算链门禁（D-187）· 实测 ~0.7s ⇒ 余量 400×
    "run_ecore_e17_smoke.py",
    # E18 电子计算征程 列侧共享与架构权衡门禁（D-191）· 含 6 条突变探针 + 还原重跑；
    # 判据骨架 = **第一原理「面积-时间乘积守恒」** + **第二原理「保吞吐 ⇒ 面积 ∝1/K²」**
    # （不保吞吐严格 −1 / 保吞吐仅电容项严格 −2 / 双项混合 ∈(−2,−1)）· 拐点 K* ·
    # 🔴 **诚实拒绝造腿**（kT/C 到位需 K≈1.05e5 ≫ 可达共享度 ⇒ 共享代价是吞吐不是精度）；
    # 🔴 保护性约束：`keep_throughput` **默认 False** ⇒ E15/E16/E17 已发布数字逐位不变。
    "run_ecore_e18_smoke.py",
    # E19 电子计算征程 列侧共享的动态代价门禁（D-194）· 含 6 条突变探针 + 还原重跑；
    # 三项动态代价（电荷注入 pedestal / 孔径抖动 / mux 建立侵蚀）+ 保护性约束（E18 逐位不变）；
    # 🔴 用**肯定性禁止短语**守诚实边界（不用 `"TOPS" not in blob`，否则误伤「绝不报 TOPS」这句正确自我否定）；
    # 🔴 突变探针须先证「真能变红」且 patch 到被消费的那份引用（血案 #3/#21）。
    "run_ecore_e19_smoke.py",
    # E20 电子计算征程 规模/误差口径归零门禁（D-195）· 含 6 条突变探针 + 还原重跑；
    # 🔴 核心 = **把对外载体数字钉死在底层模块上**（卡 tiers×4 / ceiling×4 / full_chain×4
    #   逐点对拍 —— 此前只判「登记齐全」与硬编码对硬编码，从未真拉平）；
    # 🔴 推翻已发布措辞「1D 忽略列线电阻是二阶项」：实测低估 +29.8%~+40.7%（C6 守文案不回退）；
    # 🔴 对外规模数字必须成对（5% 预算：仅IR 18 / 全链 12），单报其一即虚报能力（C3 双向探针）。
    "run_ecore_e20_smoke.py",
    # E21 能效口径门禁（D-196 · **G-D 解除但不许变松**）：三档口径（MEASURED 永久空置）+ ½CV²/Landauer 金标
    #   + 阵列主导能效与 N 无关 + 电导敏感性闭式 + 卡片 G-D/定位声明换代**防回退**（6 探针）。
    "run_ecore_e21_smoke.py",
    # E22 器件族选定 + 可行性反解门禁（D-197）：**在数字壳之前先定器件与天花板**；
    #   地板 74.9 fJ/op（主导=行线 74.3%）· 8.3 目标无族可行 · 80 目标 Flash 唯一可行（8 bit/cell 硬门槛）。
    "run_ecore_e22_smoke.py",
    # E23 外围能耗门禁（D-198）：守一次**缺陷修复不回退**（行线电容必须取 E7 真源，曾偏大 1008×）
    #   + 负结果（行线只占 0.3% ⇒ 改驱动方式无收益）+ 可达性只报条件不宣称达到。
    "run_ecore_e23_smoke.py",
    # E24 ADC 架构门禁（D-199）：连续第三次收紧瓶颈 —— 修逻辑口径（频率 200MHz→1/t_clk、门数 n²→n）
    #   ⇒ 地板 10.125 fJ/op、**ADC 98.8%**；两步式 C_tot=2C0·2^(b/2) ⇒ 1.17 fJ/op（下界）。
    "run_ecore_e24_smoke.py",
    # E25 可信度校准门禁（D-200）：用三条**实测 FOM 外锚**校核 ADC 模型 ⇒
    #   🔴 CDAC 只占 ADC 总能耗 0.6~3.6% ⇒ **E24 的两步式建议方向抓错 98%**，本段撤回。
    "run_ecore_e25_smoke.py",
    # E26 ADC 四项预算门禁（D-201）：🔴 本段的**负结论**必须被守住 ——
    #   四项物理模型只能解释实测 18~89%（4.9×）、单参数集不可标定（4.98×）、dof=−3 不可校核。
    #   守「不得宣称 ADC 模型精度」与「不得报单点地板」。
    "run_ecore_e26_smoke.py",
    # E27 N×K 联合规模门禁（D-202）：两个负结论必须被守住 ——
    #   ① 列共享 K 的收益由不可建模的 β 决定（β=0.0188 时 K=64 **净亏**）；
    #   ② E22–E26 的能效都建在 N=64，而 5% 预算只允许 N=12（ADC 项高 5.33×）。
    #   ⇒ 能效第一杠杆 = **行线电阻**（11.63× vs K 1.01×）。
    "run_ecore_e27_smoke.py",
    # E28 行线电阻门禁（D-203）：**「12 行」不是物理极限，是 M1 单端驱动的选择**。
    #   两条精确不变性（R·C 与 W 无关 · C 与 t 无关）是「换层纯收益 / 加宽只换 IR」的依据。
    #   推荐 RDL+W0.8+双端 ⇒ N=125 · vs Mythic 21.6×→2.1× · 代价 C×2 / 总功耗 +0.96%。
    "run_ecore_e28_smoke.py",
    # E29 版图可行性门禁（D-204）：🔴 把 E28 的「算得通」验成「做不通」——
    #   层栈只有 7 层（换 RDL 需 +10）· 加宽 W0.80 被 DRC 否决（临界 0.52 µm）·
    #   DRC 复杂度 O(N⁴)（N=42 需 26.4s）。三路径 realizable 全 False。
    "run_ecore_e29_smoke.py",
    # E30 层栈扩展门禁（D-205）：层栈 6→16（**纯加法**，旧 GDS 指纹逐位一致）·
    #   换层三障碍（CONT 悬空 / AP 强制加宽 / AP 行距）· **第一条 DRC 全过的换层路径**（r×40）。
    "run_ecore_e30_smoke.py",
    # E31 换层签核门禁（D-206）：修 E30 的两个**静默漏检**（DRC/LVS 取旧栈 ⇒ VIA2+ 不查）
    #   + via z 错位（VIA_AP 排在 AP 之上 ⇒ 永远悬空）+ 落垫须按上方 via 反算（M6=0.80）
    #   + 行线端帽。换层 6 层签核通过（M2 物理短路）· AP ⇒ N 12→87 · vs Mythic 21.6×→3.0×。
    "run_ecore_e31_smoke.py",
    # E32 空间索引门禁（D-207）：DRC/LVS 从 O(N⁴) 降到 N^2.35 ⇒ **N=87 从 ~7h 到 4.1s**；
    #   守「索引只筛候选、判定不变」—— 9 案例（含 5 REJECT）新旧逐条一致 + 超集性机核。
    "run_ecore_e32_smoke.py",
    # E33 端到端流程编排门禁（D-208）：**从规格到 GDS 第一次串成一条链** ——
    #   8 Stage fail-fast + 反向完备 + 每数字带 basis/claimable + 可复现对拍。
    #   守三类口径分离：能效（实测锚 ✅ / 自算下界 ❌）· 面积（同 N 代价 ✅ / 总比 ❌）·
    #   via（串联 6 ✅ / 链长 12 ❌ —— E31 曾把链长当 via 数，良率高估 2×）。
    "run_ecore_e33_smoke.py",
    # E34 数字控制壳自主建门禁（D-216）：**电子域第一次有数字链** ——
    #   自有标准单元库（n_tr 拓扑锚）+ Verilog 子集前端 + AIG + 综合 + STA + 双引擎等价性。
    #   46 判据；4 道突变探针（拓扑锚 / 位宽上下文 / 比较器方向 / 非阻塞语义），全绿 ~1.1s。
    #   🔴 守的是「数字壳到底存不存在」这件事本身（E20–E33 全程 no_digital_shell 未决）。
    "run_ecore_e34_smoke.py",
    # E35 CIM 加速器 IP 的 P&R（D-220 区）：**自建最小但诚实的布局/布线/线感知STA/GDS合并** ——
    #   终点定为 CIM 加速器 IP 硬宏（非完整 SoC 签核）；四层 + 四突变探针（C1 面积不守恒 /
    #   C2 2端网线长<L1 / C3 线载×100 不降 Fmax / C4 GDS emit≠parse），实测 ~35s。
    "run_ecore_e35_smoke.py",
    # E36 P&R 深化（D-220~D-223）：**detail route 真实金属几何 + 真实单元几何 + IP 级 DRC/LVS** ——
    #   E35 的「线」第一次画成真实金属（H=M3 / V=M4 / 弯角 VIA2）；数字单元包围盒升级为
    #   有源区标记+M1 引脚焊垫+通孔栈；对数字区路由几何跑最小线宽/间距/通孔(DRC)+连通性/短路(LVS)。
    #   5 金标（B1 detail 中心线≥MST / B2 单元几何完整 / B3 DRC 判别力 / B4 LVS 判别力 / B5 宏零丢失）
    #   + 4 突变探针（C1 画短线 / C2 缺引脚 / C3 窄金属 / C4 短路），全绿 ~64s。
    #   🔴 baseline DRC 204320 / LVS 320737 是简化 L 路由无 track 的**已知诚实事实**，只验判别力不判红。
    "run_ecore_e36_smoke.py",
    # E37（D-224）：DRC/LVS 校验器硬化（fast_drc/fast_lvs ≡ 原生逐位一致，修 short_via 漏检 +
    #   金属短路下标串位）+ track 分配拥堵负结果（每行 clique 120 vs 通道 2 轨 ⇒ 真清零需 ×14.6 面积）。
    #   3 金标（B1 等价 / B2 via=0 且拥堵不可行 / B3 拥堵量化）+ 4 突变探针（C1 重叠/C2 悬空孔/C3 窄线/C4 断网）。
    "run_ecore_e37_smoke.py",
    # E38a（D-225）：网格迷宫路由器（M3 横/M4 竖，分层独立占用）+ 可布通性诚实度量。
    #   控制组 100% 布通且 DRC/LVS 清（路由器非空转）；真实布局布通率如实报（本密度 3.2%，负结果）；
    #   密度扫描证放大即回升。3 金标 + 3 突变探针。真实几何 DRC/LVS 只作信息（单元黑盒共享终端）。
    "run_ecore_e38_smoke.py",
    # E38b（D-226）：多轮 R&R + 完整密度曲线 + 多层对比（抽象容量研究）。R&R 原子性（不丢网）+
    #   三层单调（层/密度）+ 控制组 100%。量化结论：R&R/加层/温和摊开都救不了，密度是根。CI core 369→370。
    "run_ecore_e38b_smoke.py",
    # E38c（D-227）：真实标准单元面积标定（0.266µm²/tr, Nangate45 量级）+ 可布通性重测。
    #   面积守恒（换 tech 逐位）+ cells/row 下降 + routability 提升(3.8→9.7%) + 层数单调。CI core 370→371。
    "run_ecore_e38c_smoke.py",
    # E38d（D-228）：细引脚接入逃逸 + 现实线距联调。三单调（接入/层/线距）+ 联调≥单要素 + 诚实(联调<90%)。
    #   实测联调 38.7%（vs 符号 3.8% / 仅真实单元 9.7%）；瓶颈=网络密度/布线容量，需更大 die。CI core 371→372。
    "run_ecore_e38d_smoke.py",
    "run_ecore_e38e_smoke.py",
    "run_ecore_e38f_smoke.py",
    "run_ecore_e38g_smoke.py",
    # E39（A2 · 消化 E38g 负结果）：多 track 通道路由模型 + 可锚几何判据。
    #   密度三法互证 / 左边界最优性(轨道数==d) / 多 track 阈值(T≥d⇒100%) / T=1 复现 E38g 布不通。
    #   净增 0 锚（整数精确量 resid≡0 ⇒ 以门禁几何律形态落地）。CI core 375→376。
    "run_ecore_e39_smoke.py",
    "run_ecore_e40_smoke.py",
    "run_ecore_e41_smoke.py",
    "run_ecore_e42_smoke.py",
    "run_ecore_e43_smoke.py",
    "run_ecore_e44_smoke.py",
    "run_ecore_e45_smoke.py",
    # E47（D-239 · 多角 PVT 接主链）：把单角 tt 升级为 min/typ/max 窗口。
    #   τ 拆成金属段 + 通孔段，两段各带自己的角因子（kv 比 kr 更宽：接触电阻工艺灵敏度不同源）。
    #   **12 判据**：加法闭合 / 语义对照组 / tt 纯增量 / 定理退化(kv:=kr ⇒ 精确标量积) /
    #   非平凡(各网窗口因网而异) / 通孔主导 / 三角单调 / 闭式界 / 反向探针 / 同源 / 确定性 / 耗时。
    #   净增 0 锚（浮点组合 resid≡0）⇒ 门禁形态。CI core 382→383。
    "run_ecore_e47_smoke.py",
    # E48（D-240 · M2 逃逸走线）：让 M2 承担「引脚 → 列」的横向偏移（真实设计做法）。
    #   结果：M3 跳线 **8→0**、trunk 总长 **−22.6%**；但**间距回收被证伪** —— gap 退回 0.36
    #   时路由层 DRC 归零(4→0)却在 **M2 层**出 4 条（同 y 两引脚净空仅 0.12µm，内向逃逸总量 0.02µm）。
    #   **9 判据**：默认零 DRC ∧ 间距不可回收扫描 ∧ 几何必然性 ∧ 反向探针 ∧ trunk 缩短 ∧ 确定性 ∧ 耗时。
    #   净增 0 锚 ⇒ 门禁形态。CI core 383→384。
    "run_ecore_e48_smoke.py",
    # E49（D-241 · 规模上探）：12…1024 单元阶梯实测 + DRC 复杂度指数拟合 + 失败构成。
    #   查出并修掉两个真缺陷：① 列被推远后**成片的 M3 长跳线**（跳线只能画在引脚 y 上，
    #   同行同 y 必叠，64 单元实测 41 条）；② 逐引脚逃逸额度必须**按方向**算、判邻必须按
    #   **y 区间重叠**（`round(y,2)` 分带会把 535/530nm 错开 ⇒ 漏 2 条）。
    #   **10 判据**：全规模零 DRC / 12 单元回归 / 列失败率单调 / 复杂度指数 / 瓶颈定位 /
    #   反向探针 / 额度闭式 / 外推上界 / 确定性 / 耗时。净增 0 锚 ⇒ 门禁形态。CI core 384→385。
    "run_ecore_e49_smoke.py",
    # E50（D-242 · 宽度/通道权衡）：把 E49 的「扩规模必须等比加宽 die」做二维扫描量化。
    #   结论是那句话**不完整**：加宽单独做是**负收益**（CH=1.60 下 cols 4→32 布通 51%→0%），
    #   必须**同时加高通道**；最优点真实存在（4 个 CH 切片全单峰），256 单元在 cols≈24/CH=3.4
    #   ⇒ 布通 56.9%→87.3%、面积 +71%。剩余 ~13% 的根因是**每网独占跨行 M4 竖线**
    #   （候选列 2.6× 只多 2 网，**证伪**「候选列不够」）。
    #   **10 判据**：单峰 / 峰值随 CH 单调 / 最优点随 CH 上移 / 加宽负收益 / 面积代价 /
    #   证伪候选列 / 最优点零 DRC / 最优点有界 / 确定性 / 耗时。净增 0 锚 ⇒ 门禁形态。CI core 385→386。
    "run_ecore_e50_smoke.py",
    # E51（D-243 · 行内局部布线）：E50 的 87% 卡在「每网独占跨行 M4 竖线」，本版去验最直接的出路
    #   —— 让网在行内互联（60~80% 的内部网全引脚同行）。**结果：被证伪，三个独立证据**：
    #   ① 行内 M3 水平段必撞同行异网 pad（布通 +0 网、DRC 0→786 条）；
    #   ② 行内 M2 只放得下 1 条轨道（INV 空隙 345nm vs 需 340nm，余量 5nm）；
    #   ③ 列分配迭代零收益（冲突来自「同行引脚 y 必然重叠」，不是区间长度）。
    #   并给出 87% 的结构解释：**列供给/需求比恒定 1.33–1.43**（加宽让分子分母同比例增长），
    #   通道 CH 3.40→6.00（T 9→17）完全饱和 ⇒ 唯一杠杆是**加层 M5**。
    #   **10 判据**：行内 M3 不可行 / 行内 M2 空间 / 列迭代零收益 / 通道饱和 / 供给需求比恒定 /
    #   nocol 不归零 / 动机成立 / 全档零 DRC / 确定性 / 耗时。净增 0 锚 ⇒ 门禁形态。CI core 386→387。
    "run_ecore_e51_smoke.py",
    # E52（D-244 · 节点参数化）：把「工艺节点」变成可替换参数集，并派生「行内可用轨道数」。
    #   回答用户质疑（「成熟 EDA 肯定做得到」）—— **成立**：87% 是我把 0.35µm 级规则写死的结果。
    #   pad 240nm（=VIA+2·ENC 的必然）把行内空闲带压到 2 条，而 pin access 正好用掉这 2 条
    #   ⇒ M2 不能做布线层 ⇒ 只剩 M4 一层竖直 ⇒ 列供给/需求比恒 1.33–1.43 ⇒ 渐近线。
    #   DEMO28（pad 70nm）：行内 **5 条**，扣 pin access 剩 3 条 ⇒ 行内可行 ⇒ 列需求 **0.512×**。
    #   🔴 关键反例：**等比缩规则无效**（pad/节距/行高同比缩 ⇒ 轨道数仍 2）。
    #   **9 判据**：节点派生 / 等比缩无效 / pad 是头号消费者 / 现有实现被占满 / 列需求比 /
    #   换节点可行 / 可复用 / M2 竖直实测不可行 / 耗时。净增 0 锚。CI core 387→388。
    "run_ecore_e52_smoke.py",
    # E53（D-245 · HD 库 + 行内布线）：**打破 E50/E51 的 87% 天花板**。
    #   E51 判定「行内布线不可行」结论对、原因错：不是没资源，是①水平段画在**引脚 y**（必撞同行焊盘）
    #   ②DEMO45 的 240nm 引脚 pad 把行内空隙吃干（带间最宽 0.123µm < 一个节距 0.36µm）。
    #   本版：① 按 28nm 级规则重画 INV/NAND2（pad 70nm、**等高行** 1000nm、面积小 2.75×/3.42×、
    #   行内 5 条轨道且两单元 y 完全一致）② 行内水平段放**空闲 y 带**、竖段只准穿过本网自己的引脚带。
    #   实测 64 单元布通率 **64.1% → 94.9%（+30.8pp）**，12/64/128/256 **全档 DRC 0**。
    #   **11 判据**：HD 库零 DRC/LVS / 几何收益 / 共用轨道网格 / 规则换面有牙 / 切换逐项还原 /
    #   DEMO45 空隙不足 / 布通率提升 / 全档零 DRC / 双探针 / 确定性 / 耗时。净增 0 锚。CI core 388→389。
    "run_ecore_e53_smoke.py",
    # E54（D-246 · DFF 进 HD 库）：库里唯一的时序单元。22T = 11 列 × (1P+1N)，TG 主从 + 输出缓冲。
    #   为画它必须先补两处基础能力：① `dcells` 的跨层桥接从「只有 CONT 硬编码」改成**表驱动**
    #   （M1↔M2↔M3，否则单元里一放 M2 走线 LVS 就看不到连通）；② DRC 增加 M2/M3 的宽/间距。
    #   版图：M1 只做水平总线（8 电平共享）、M2 只做竖直跨层；TG 的 P/N 栅断成两条 poly（互补控制），
    #   互补时钟拆成低段+高段用 M2 竖链跨接。实测 **DRC 0 / 双射 LVS 0**，22 器件 / 13 网 / 2.5 µm²。
    #   **10 判据**：开关级功能(正沿) / 器件数口径(22 vs 24) / 通孔表一致 / 总线电平不重叠 /
    #   DRC+LVS 双零(含「旧 canon LVS 必误报」) / 代价 / 双反向探针 / 相位反了必失效 / 确定性 / 耗时。
    #   净增 0 锚。CI core 389→390。
    "run_ecore_e54_smoke.py",
    # 🔴 v0.9.358 E55 · **单元内部图形接入 DRC**（D-247）：把「哪块图形属于哪个网」从几何
    #   连通性（结果）里拆出来单独记成**网标签**（设计意图），于是两套口径互为对照 ——
    #   标签不同而几何相连 ⇒ 短路必报（旧口径是「几何并成同一分量就当同网」⇒ 短路静默）。
    #   `compose` 把多颗单元/走线拼成**一个 Cell**，联合场景原样复用同一份 `run_drc`
    #   （不造第二套检查器）。实测三处旧口径静默现已必红：完全重合 / 跨行错位 / 走线穿单元；
    #   另修 `diff_seg` 按 role 字符串跳过的坑（拼接后不同实例同名 ⇒ 跨单元异网有源被静默放行），
    #   并补 VIA2/M4 桥接（否则走线在联合图上无连通性，8 单元 unrouted 7→56）。
    #   实测：8 单元布局 + 走线联合签核 **DRC 0 / 短路 0 / 待布线 0**；abutment 下界 = M1 最小间距
    #   30nm（可推可测单调）；abutment 后合成电路双射 LVS 仍通过。净增 0 锚。CI core 390→391。
    #   **23 判据**：标签全覆盖 / 命名规则 / 非信号层 / 布线器双视图 / 障碍带网名 /
    #   abutment 必报 / 阈值闭式 / 单调 / 三处反例+复绿 / 网表装配 / µm-nm 零误差 /
    #   待布线口径分离 / 走线联合 / 真接线 / 桥接表一致 / 穿线必红 / 合成 LVS 正反 / 规则参数 / 老单元自动标签 / 耗时。
    "run_ecore_e55_smoke.py",
    # 🔴 v0.9.360 **S1 统一数据模型（B1）**：把「电子域各模块各说各话」这件事收口。
    #   此前 6 类对象（矩形/引脚/单元视图/实例/线网/布局）分散在 13 个模块里各定义一份，
    #   每加一项能力就要写一次转换 —— 这是「加了 12 个模块却没进主链」的结构性原因。
    #   `lda_l2/model.py` 用**适配器**把它们统一（不改既有模块一行），并用三条纪律守住：
    #   单位进字段名（`_nm`/`_ff`/`_ps` 是后缀不是注释）· 长度必须是 nm **整数值**
    #   （`70.0` 归一化、`70.5` 报错 —— 上游 HD 库确有 10 处 `70.0`）· 保留**全量几何**
    #   而非只留引脚（否则等于把 E55 修掉的「内部图形盲区」再造一遍）。
    #   门禁首跑即抓到一处真缺口：`dhdlib` 的 DFF 四个信号引脚（CLK/D/Q/QN）**声明了
    #   70×70 pad 但从没 append 进 rects** ⇒ 布线器会当它可落孔而实际只有 30nm 走线穿过。
    #   根因是 E54 结构性几何矛盾（DFF 电平间距 60nm < pad 70 + m1_s 30 = 100nm），
    #   不在本版硬修 ⇒ 改为**双向登记**判据：新缺口必红、修好忘删登记也红。
    #   实测 13 判据 / 0.28s；往返双射五颗单元逐位一致；适配器只读（既有模块零改动机核）。
    #   净增 0 锚。CI core 392→393。
    "run_l2_model_smoke.py",
    "run_webui_entry_smoke.py",
    # 🔴 v0.9.213 光子计算 SoC 案例卡（/api/soc_demo · #sec-soc）跨源一致性 + 前端取值路径门禁：
    #   卡内 WDM/TDM 杠杆常量 ≡ lda_l2 真源（soc_wdm/soc_tdm）逐位同源 + 反向探针（改真源必红）；
    #   端点接线 / 三入口面齐备 / verdict 恒 DESIGN_SIGNOFF；零外部光学 SDK / 零能效键 / 诚实边界；
    #   纯文本解析 + 轻量 import，零浏览器零网络。CI core 306→307。
    "run_soc_ui_smoke.py",
    # 🔴 v0.9.169（D-193）WebUI 案例卡前端**取值路径**门禁 —— 把血案 #32 机器化：
    #   E17-e 生产实测发现前端取 `synthesis_law.serial_ns` 而该值实际在 `.demo` 下 ⇒ **三格显示 0.0**，
    #   靠人肉翻生产页才发现。后端侧一切门禁（案例卡 B1–B24 / API 验收）**看不到这一层** ——
    #   它们只保证 JSON 里有值，**不保证前端问对了地方**。
    #   本门禁：① 别名**时间线**（`DB` 被声明两次 ⇒ 必须按位置取最近绑定；朴素全局映射造 63 条假阳性）；
    #   ② 每条引用路径在真实 `case_card()` JSON 上逐段解析（排除 JS 内建成员 `.map`/`.length` 等）；
    #   ③ 反向完备（每个 `device_*` facts 块都必须被引用）；④ 3 条突变探针 + 还原重跑。
    #   🔴 首次运行即抓到 **2 处真实渲染 bug**：`DB.dibl_mv_per_v`/`DB.r2_exp_law`（该处 `DB` 已重绑为
    #   `device_budget` ⇒ 渲染 0.0）与 `DWY.cells_64_p_1e-3`（JS 减法 ⇒ NaN）—— 均已修。
    "run_webui_ecore_render_path_smoke.py",
    # 🔴 v0.9.171（2026-10-02）阶段 4 · L6 参考设计门禁（W4-1）：光子/模拟混合 AI 推理加速器。
    #   把光子 MZI 网格（第 1 层 · 正交约束 + 移相器相位量化）与 E3 模拟交叉阵列
    #   （第 2 层 · DAC/ADC 量化）拼成端到端 2 层 MLP 分类器，vs 全精度数字 golden
    #   逐项误差归因（相位量化 ↔ DAC/ADC）且随位数下降。14 项自检 + 跨源核对 +
    #   3 道突变探针（量化旁路/标签破坏/网格错配，进程内 patch.object —— 沙箱禁 spawn）。
    #   诚实边界：合成数据集只证链路行为 · 不报 TOPS（电路级模型无 PDK）。CI core 260→261。
    "run_ai_accel_ref_smoke.py",
    # 🔴 v0.9.171（2026-10-02）阶段 4 案例卡门禁（W4-2）：/api/accel_demo（光子/模拟混合
    #   加速器 · 跨域拼接）。守三纪律：只读可达（GET_ROUTES · 不进 HEAVY_POST_PATHS）·
    #   诚实边界（verdict 恒 DESIGN_BUDGET · 主张面无 TOPS/实测宣称 · gaps 自洽）·
    #   跨源一致（卡内数字与模块现算逐位同源 · 前端三件 · hash 映射）。2 突变探针。CI core 261→262。
    "run_accel_case_smoke.py",
    # v0.9.172 · D4 交付闭环扩面（ecore + 超导量子）：统一编排 build_domain 一次跑完
    # 「几何 → 真 GDS → DRC/LVS 双闸 → 确定性 sha256」，只读消费 ecore/layout 与
    # lda_qeda/sc_array（不重造几何/DRC/LVS）。13 判据 + 3 突变探针（空 GDS / DRC 伪造
    # REJECT / ghost 未接门禁域）。CI core 262→263。
    "run_d4_domain_smoke.py",
    # v0.9.172 · D4 扩面案例卡门禁（/api/d4_demo）：只读可达 + 诚实边界（verdict 恒
    # DESIGN_BUDGET · 逐域 sha256 与模块现算逐位同源）+ 前端 sec-d4/runD4/CASE_MAP +
    # onclick 接线反向完备 + 3 突变探针。CI core 263→264。
    "run_d4_case_smoke.py",
    # 🔴 新征程（2026-10-02）光联接模块 M0+M1 案例卡 前端取值路径 + onclick 门禁：
    #   把血案 #18/#19「JSON 里有值 ≠ 前端问对了地方」机器化到 sec-oi 面板：
    #   renderOi 每条取值路径（d./m1./rp./dv./sp./fx./rq./c./m./g.）拿到真实
    #   oi_case.case_card() JSON 上逐段解析 + 反向完备（每个展示字段都必须被引用，
    #   含 M1 块顶层 + ring_plan/driver/spec_points[]/m0_fixes[] 五组）+ onclick
    #   接线反向完备 + 6 突变探针（抹字段/删接线/M1 抹路径/M1 多字段×2/边界假绿，
    #   先证能变红）。首次运行即抓到 1 处真实渲染 bug（取 g.label 而 JSON gaps 实为
    #   g.title ⇒ 缺口标签 undefined）；M1 加厚时探针⑥又抓到**门禁自身**的真 bug
    #   （`_js_ref_ok` 未命中误返回 True ⇒ 短路径被前缀假绿），已修为「非标识符收尾」。
    "run_webui_oi_render_path_smoke.py",
    # 🔴 v0.9.177 · 光联接模块征程 M1（吃狗粮）· **清偿 M0 遗留的 CI 覆盖欠账**：
    #   M0 收官时建了 `run_oi_m0_smoke.py` 却漏登记任何回归集 —— `run_ci_coverage_gate_smoke`
    #   的 ①/⑥ 判据因此长期为红（孤儿 smoke，坏了不响）。随 M1 一并接线。
    #   M0 = 链路功率预算（闭式≡级联 · B19 无源无增益 · 隔离/IL · 星型网重复计数引擎回归）
    #   + 3 突变探针（窄间隔/超大光纤损耗/缺模型，先证能变红）。
    "run_oi_m0_smoke.py",
    # 🔴 v0.9.177 · 光联接模块 M1（800G · 8×100G PAM4）门禁：闭式 golden（一阶低通 / 级联
    #   EO S21 解回代 / RC 带宽 / 色散展宽 / PAM4 平坦 Q / 所需 SNR 仿真⟷闭式 / 驱动-TIA
    #   t90 闭式⟷RK4）+ 梳齿规避信道规划（搜索解⟷常量 · 规划 minXT≥15dB · M0 默认必红 ·
    #   旧「FSR>跨度」规则会拒）+ 集成（800G 聚合 / B19 / 闭式≡级联 / 8 通道隔离 / 无缺失
    #   模型）+ 逐设计点按声明 expect 断言 + 诚实披露键 + 5 突变探针 + 还原重跑。
    #   实测 ~4s ⇒ 入 `_BUILTIN_TIMEOUT_OVERRIDE`(120s) 留足余量。
    "run_oi_m1_smoke.py",
    # 🔴 v0.9.178 · 光联接模块征程 **M2（1.6T = 8×200G PAM4）** 门禁：级联 FEC 与
    #   RS-only 两套 pre-FEC 门限口径（802.3dj：4.8e-3 vs 2.4e-4）+ LPO「模块内无 DSP」
    #   ⇒ 只能走 RS-only 的内码增益口径（2.744dB，实测 LPO 代价 3.169dB=增益+ISI 差）+
    #   规格锚 A1–A5（含窗口判据 + 同源自洽 + 20× 门限比反向判据）+ 逐设计点按 expect
    #   断言 + 分因（disp_limited/bw_limited 不同源）+ 手算复现接收噪声上界 39.13dB +
    #   7 突变探针 + 还原重跑。实测 5.77s ⇒ 入 `_BUILTIN_TIMEOUT_OVERRIDE`(120s)。
    "run_oi_m2_smoke.py",
    # 🔴 v0.9.178 · **G-OI2 收发器真 GDS 门禁**（M2 新征程吃狗粮核心交付）：真 GDS +
    #   平台解析器读回 + 双闸（DRC 逐器件 + LVS 零违规）+ 拓扑自洽（3N+3/3N+1）+
    #   端口同源（无序最近匹配）+ **布局纪律三前提两条独立通道**（T5b/T5c 读 builder
    #   标量 ⟂ T5d 走 `layout_discipline_ok` 读 port_anchor 反推）+ 片外 fiber 不落版图 +
    #   环半径闭式同源 + **逐规模 n∈{1,2,4,8,12} 双闸**（首版三个硬编码坐标只在 n=12 崩）
    #   + 反例 V1/V2（同序 ⇒ 36/28 处交叉，证明「反序」是必要条件）+ 6 突变探针 + 还原。
    #   实测 0.63s（冷启 ~10s）⇒ 入 `_BUILTIN_TIMEOUT_OVERRIDE`(120s)。
    "run_oi_transceiver_pnr_smoke.py",
    # 🔴 v0.9.180 · 光联接模块征程 **M2b（G-OI5 · 多通道均衡/热调/热串扰Γ/良率MC/封装
    #   容差）** 门禁：CTLE 复频响 + penalty 新口径（10log10(∫G²df/F)，基准=平坦）+ 8 通道
    #   均衡拉平 + 热调单真源 S（只报 mW）+ 热串扰 Γ（Θ 二维薄片对数解 ⟷ 有限差分热网络
    #   第二独立通道，误差随网格单调降）+ 良率（闭式 erf ⟷ MC N=20000 固定 seed）+ 封装
    #   对准容差（先扣模场失配底）+ C1–C13 规格锚 + 探针 P1–P8 + 还原重跑。
    #   实测 ~20s（MC 样本主导）⇒ 入 `_BUILTIN_TIMEOUT_OVERRIDE`(120s) 留足余量。
    "run_oi_m2b_smoke.py",
    # 🔴 v0.9.181 · 光联接模块征程 **M3（3.2T / CPO）** 门禁：400G/lane 带宽墙
    #   （行波电极 TWMZM 闭式 |H|=(1/L)∫₀^L e^{−qx}dx，🔴 虚部须减光相位基准
    #   ω·n_g,opt/c；第二通道 ABCD 梯形链收敛 + 末端 Z0=√(z/y) 匹配 + RC ∝1/L²）
    #   + CPO 电通道（电报闭式 e^{−γL} ⟷ 1D FDTD Yee 对拍渡越时间；🔴 √f 律**只在
    #   R 主导子带**成立、RL 主导区漂移如实披露；NEXT 功率比 K²(F/f₀)⁴/3，k=0 ⇒ 真 −inf；
    #   PDN 地弹 V=L_pdn·di/dt 量级披露）+ die↔die 热（两串热阻 ⟷ M2b 热网络第二通道）
    #   + 闭环热调（🔴 首版发散 1e88 K 的根因：S=dλ/dP 已含自热却再抄一份小 125× 的
    #   r_th 且热通路算两遍 ⇒ 改**代数解** T_ring=max(T_free,T_set) + 单通路一致性判据）
    #   + 逐项 mW/W 功耗账（🔴 只 mW/W，不报 fJ/bit、pJ-op、TOPS、TOPS-W）
    #   + G-OI6 2.5D 版图签核（真 GDS + 光引擎**真复用** M2 builder + 电层 DRC +
    #   几何-拓扑 LVS，🔴 通用导出对 ring REJECT 如实报出不改叫 ACCEPT）
    #   + C1–C14 规格锚 + 探针 P1–P10 + 还原重跑。实测 ~3s ⇒ timeout 120s 留足余量。
    "run_oi_m3_smoke.py",
    # ── 光联接模块征程 M4（CPO 形态深化 · 热-光-电协同设计空间）────────────────
    #   46 判据（波段一致性 D4 / dλ/dT 双通路互锁 / 热-光-电耦合链 / 固化点预偏移代数解 /
    #   热态信道重规划 / 三形态三域矩阵 / FAU CTE 失准 / 三域 Pareto + VπL 诚实断口）
    #   + 真实输出禁词扫描 + 探针 P1–P11 + 还原重跑。实测 ~2s ⇒ timeout 120s 留足余量。
    "run_oi_m4_smoke.py",
    # ── 光联接模块征程 M5（VπL 断口结算 · 可行域闭式 + 双口径对拍）────────────
    #   🔴 39 判据（披露面 / 6 条独立重算 / 带宽律证伪 1/L² / 可行域充要条件双向 ≥2 成员
    #   / 双口径对拍 + 断口跨模块接线 / 6 条必 raise 反例 / 结构保护）+ 探针 P1–P8 + 还原重跑。
    #   P1/P2 是「抹平断口必红」双探针。实测 ~2s ⇒ timeout 120s 留足余量。
    "run_oi_m5_smoke.py",
    # ── 光子存储征程 PM-M0（非易失光子存储**单元**设计 · 闭式基线 + 缺口台账）──────
    #   33 判据（**含** 6 条突变探针 P1–P6）——材料锚守卫双向 / 跨来源离散度如实报 ≥10×
    #   / 🔴 Γ 无关闭式律 IL_π≡(10/ln10)2πk/Δn / 闭式⟷分片双方法互证 / 对比度随 L 单调
    #   / 写能量预算 + 字段级消费审计 / 缺口 `closed ⇔ evidence_ok` / 肯定式面禁词扫描；
    #   探针含「损耗∝Γ² 必破律」。
    #   实测 ~0.2s ⇒ timeout 120s 留足余量。
    "run_pm_m0_smoke.py",
    # 光子存储征程 PM-M1 门禁（JMAK 动力学 + 多电平可行性律）：24 判据 + 5 探针。
    #   核心律 r=k_a/(k_c−k_a) ≤ r_max（Γ/L 无关）+ demo 点 16级@6%@BER1e-12 实证。
    #   实测 ~0.3s ⇒ timeout 120s 留足余量。
    "run_pm_m1_smoke.py",
    #   光子存储征程 PM-M2 门禁（瞬态热锚 / 淬火窗口 / 临界冷却律 / drift 多源 / 缺口台账）：
    #   40 判据（**含** 7 条突变探针 P1–P7）——D 逐源 ≥2 ∧ 字段级消费审计 / R_crit 双口径
    #   同数量级 / τ∝L² 二阶标度 / ν 幂律两路互证 / 保持窗口对数域不变性（代数恒等 caveat）
    #   / 🔴 光学域机器判定「无直接锚」/ 缺口人机两源一致 ∧ 披露守卫。
    #   实测 ~0.3s ⇒ timeout 120s 留足余量。
    "run_pm_m2_smoke.py",
    # ── 光子存储征程 PM-M3（阵列版图 · 真 GDS + DRC/LVS + 独立解码复核）──────────
    #   22 判据（层号跨源一致 / 端口契约三处同步 / 🔴 端口锚点非退化（防缓存 id 复用毒化）
    #   / 容差纪律 / 规模档逐档 DRC PASS + LVS ACCEPT(0) + 独立复核 / 独立解码 == 生成端声明
    #   / 预算恒等式 / pitch 上游同源 / 披露守卫 / 🔴 内置快照 schema == 仓库报告 JSON）
    #   + 探针 P1–P5（binding 可翻转 / 截断必 raise / 单点改层号 / 期望错配 / 容差可证伪）。
    #   实测 ~6s ⇒ timeout 300s 留足余量。
    "run_pm_m3_smoke.py",
    #   光子存储征程 PM-M4 门禁（外设与系统 · 读出链 + 写驱动 + 系统误码预算 + 2.5D 签核）：
    #   57 判据（**含** 5 条突变探针 P1–P5）——上游同源 / 读出链 5 条恒等式 / R_f 上界=带宽反函数
    #   + SNR 非降 / 写驱动 R≡R_sheet·L/w ∧ E≡P·t / ε_tot≡√Σε_i² ∧ 瓶颈=argmax /
    #   🔴 ε_drift 算自 M2 ν 锚（非字面量）/ 2.5D 独立解码 ≡ 2×通道数 ∧ 密度瓶颈可翻转 /
    #   披露守卫 / 🔴 内置快照 schema == 仓库报告 JSON。
    #   + v0.9.293 H1–H8（PM-G8 电-热-光联仿）：pm_thermal 自检 / 卡内数值 ≡ 模块现算（正则取断言值）/
    #     稳态 P≡ΔT/R_th / C_th·ΔT≡P·τ / 阶跃 τ 点==1−e⁻¹ / 功率比×热阻比≡1 /
    #     🔴 **绝对量级锚点**（比值判据抓不住量级错，由 H6b 兜住）/ 🔴 未擅自改对外数字（H7）/ 反向探针。
    #   + v0.9.311 T1–T11 + U1/U2 + F1b（`PM-G9a` 外设参数物理核验/作用域）：响应度硬上限
    #     `R ≤ λ/1239.84`（η≤1）∧ 真实链路 `SNR(2R,P/2)≡SNR(R,P)` ∧ `P_min·R≡u*` ∧
    #     🔴 **`worst_pair` 是退化标签**（15 对同 SNR，min() 按浮点噪声挑）∧ 方阻作用域
    #     `P∝1/R_sheet`(电压驱动) ⇄ `V∝√R_sheet`(恒功率) ∧ 3.3 V 直驱过驱 ≥5×；
    #     U1 = `pm_case.run_selfchecks()` 接线（此前**无任何门禁调用**，⑥ 静默红 18 版）。
    #   + v0.9.312 V1–V9（`PM-G10a` endurance 可判定边界）：`δ=0` 闭式 ≡ `pm_m4` BER 二分
    #     （两条独立路线，log 空间 5.7e-14）∧ 两累加口径的 δ 界差 √N（N=10⁶ ⇒ 1000×）∧
    #     反解回代 / 标度律（1/δ² vs 1/δ）/ 0 失效样本量闭式（90/90 ⇒ 22 件）∧
    #     🔴 **判词锁死 `not_modeled`** ∧ 🔴 「体积比单独推不出循环数比」。
    #   实测 ~0.7s ⇒ timeout 120s 留足余量。
    "run_pm_m4_smoke.py",
    #   光子存储征程 PM-G7 结算门禁（光学域 drift 实测锚 → 主账口径翻转）：
    #   20 判据（**含** 5 条突变探针 P1–P5）——锚表结构（三种 kind + DOI 源 + 无本项目
    #   实测自称）/ 机器判定翻转 / ν_T 上界纯算术重算 + 防漂移守卫 / 主账 ε_drift 恒等式 /
    #   🔴 口径翻转（主账 vs 旧电学代理，比值 >100）/ 1 年保持 all_ok ∧ 瓶颈 write /
    #   下界语义 / 并报完整性 / 缺口台账（结算≠删行 ∧ 未闭合缺口全披露）/ 🔴 快照
    #   schema == 仓库报告 JSON / matlib 透传 / 披露守卫。探针：floor×100 ⇒ 预算跟着翻
    #   （真读锚）/ 清空锚表 ⇒ pre-fix 行为复现 / nu_ub 与 floor 不一致 ⇒ raise /
    #   P4 台账判据变异六改必红 / P5 D1b 精确指纹（偷加/偷删/换名必红）。
    #   实测 <1s ⇒ timeout 120s 留足余量。
    "run_pm_g7_settlement_smoke.py",
    #   光子存储征程 PM-M5 国际对标收官门禁（规格锚逐条对拍表）：
    #   21 判据（**含** 6 条突变探针 P1–P6）——对拍表结构 / 🔴 本账值同源（M1/M4/M2 现算）
    #   / 比值现算 / 三带规则边界 / drift 行=自洽行（非独立对标）/ endurance 行=不可判
    #   （PM-G10）/ 密度行 no_anchor / 锚 DOI 完整性 / 缺口终态同源 / 聚合披露 /
    #   🔴 B11 Γ 口径敏感**并报**（PM-G2 标定 ⇒ PM-G11：胞长/密度两行带 `gamma_sensitivity`
    #   ∧ 越窗判定为真 ∧ 注记含「并报」）/ 快照一致性 / 🔴 C2 **内置快照 == 仓库报告 JSON**
    #   （逐键 · 补 m5 长期盲区 —— 此前 m3/m4 有、m5 无）；探针=改锚 ⇒ 行跟着翻（P1/P2）、
    #   _ev_g10 真读对拍表（P3）、禁词（P4）、P5 反 CWD 依赖（chdir 后仍能定位同一报告）、
    #   🔴 P6 C2 反向探针（篡改快照副本 ⇒ C2 必红，防恒绿空转）。
    #   实测 <1s ⇒ timeout 120s 留足余量。
    "run_pm_m5_smoke.py",
    #   光子存储征程 PM-M6 门禁（相位域（干涉/谐振）多电平口径 · PM-G6 结算）：
    #   33 判据（**含** 7 条突变探针 P1–P7）——相位域锚结构（≥5 measured ∧ 仿真不冒充实测）
    #   / 🔴 FOM 闭式自洽（FOM ≡ π/IL_π ⟷ Δn/(8.6859k)，两条独立写法）/ MZI 等强度间距
    #   **精确反演** φ=2arccos(√I) / 可行性核心律（可行 ⇔ FOM ≥ π/IL_budget ⟷ IL_π ≤ 预算）
    #   / 窗口端点自洽（含 k=0 零吸收特判，防 0·∞=nan）/ 🔴 **Γ 与 L 不变性**（12 组扫描）
    #   / 🔴 位深公式与 M1 `seven_bit_readout_floor` **交叉验证**（取整边界互换）/
    #   谐振增益-带宽积守恒 K=F/π / 漂移观测方程自洽 ∧ 明标非定量结论 /
    #   域守卫 L<L_π 必 raise / 对拍表结构 ∧ regime_mismatch / 缺口台账（G6 闭合 ∧
    #   G2/G10 仍开放）/ 披露 + 肯定式面禁词 / 🔴 JSON 出口安全（dumps(allow_nan=False)）/
    #   🔴 默认 l_um=None 各读出入口不崩 ∧ 报告 l_um == 解析 L_π（防「漏解析」回归 · v0.9.196）。
    #   探针：k×10 & Δn×2（判别力）/ FOM 漏 2 因子（对公式形式敏感）/ Γ 乘回 FOM（不变性
    #   有判别力）/ 禁词放肯定式面 / L<L_π 必 raise / 注入「漏解析 l_um」⇒ 默认路径必崩。
    #   实测 <1s ⇒ timeout 120s 留足余量。
    "run_pm_m6_smoke.py",
    #   光子存储征程 PM-G2 结算门禁（Γ 模场重叠因子的**自研场求解标定** · 结算即抓出跨档断口）：
    #   28 判据（**含** 8 条突变探针 P1–P8）——n_pcm 多源现算 / Γ 主账非退化 / 🔴 **独立离散
    #   一致**（半矢量 collocated ⟷ 全矢量 staggered，两套代码路径 ⇒ 实现无关性）/ 微扰法
    #   同量级 / 网格收敛 + 窗口不变性（1D 平板 **独立维度**）/ 对照比值现算复现 /
    #   披露（claim_kind=simulation ∧ **计算值不作 golden**）/ 肯定式面禁词 / 🔴 JSON 出口安全
    #   / 几何对齐守卫（非整数倍网格必 raise）/ 复现性 / 对拍表（含「独立离散互证」行）/
    #   🔴 **下游断口 PM-G11**：1/Γ 缩放律精确复核（rel 1.4e-16）∧ 现役设计点**越出**标定口径
    #   可行窗 ∧ 披露含「重标定」/ 🔴 **Γ-无关量现算互等**（IL_π ∧ M1 判据 r 两档 Γ 下一致
    #   ⇒ 「Γ 与 L 同时约掉」是算出来的）/ 缺口台账（G2 闭合 ∧ G11 登记且开放 ∧ 不变式保持）。
    #   探针：PCM 厚度×2 / 积分区改全区域⇒Γ≡1 / 非对齐必 raise / 禁词注入 / 单格退化 /
    #   🔴 顶点掩码带容差⇒Γ 虚高（复现 v0.9.198 实发缺陷）/ 窗口压到 L=0.6 /
    #   🔴 抹平 Γ 断口（标定 Γ := 假设 Γ ⇒ 越窗判据翻转，证明它是真算出来的）。
    #   实测 ~23s（细网格收敛档主导）⇒ 入 `_BUILTIN_TIMEOUT_OVERRIDE`(300s) 留足余量。
    "run_pm_g2_smoke.py",
    #   光子存储阵列案例卡前端门禁（取值路径 + 反向完备 + onclick）：
    #   29 判据（**含** 10 条突变探针：P1–P6b + W8-P1 + W9-P1 + W10-P1）——取值路径
    #   逐条解析 / 顶层键 + 嵌套块 + 项目块反向完备 / 面板 DOM 契约 /
    #   路由登记且不进 HEAVY_POST_PATHS / W8 里程碑 gate == 后端门禁实跑数 / W9
    #   `run_ci_regression` 注释判据数 == 实跑数 / W10 README 当前版行判据数 == 实跑数
    #   （度量工具按行首锚定 · 治「同一数字手写四处必漂」）/
    #   🔴 W10b 反向完备：当前版本行至少含 1 条可对照条目（防 W10 空转恒绿）。
    #   P6b 为「修复前实现恒返回空集」的假绿复现 —— 本轮修掉 `_block_keys("a[]")` 恒绿缺陷。
    #   实测 <1s ⇒ timeout 120s 留足余量。
    "run_webui_pm_render_path_smoke.py",
    #   CI 门禁自身契约（棘轮时序 + 退出码契约 + cwd 相对路径 / printf 模板 / 注释数字守卫）：
    #   25 判据（**含** 8 条突变探针 P1–P7 + F6 续跑判据 + F7 异常终止跨平台判据）——组 A 棘轮时序 A1–A6 / 组 B 退出码契约 B1–B3 /
    #   组 C C1 `make_check` 拒 printf 模板 + C2 全仓 AST 扫 cwd 相对读法（不做白名单）/
    #   组 F 分档纪律 F1–F5（v0.9.360：快档真子集 / 排除集由台账驱动 / 快档耗时占比 <25% /
    #   完整 core 凭证与当前道数一致 / 凭证四形态反向探针 —— 把「发布前跑 full」变成判据）。
    #   实测 <5s ⇒ timeout 120s 留足余量。
    "run_ci_gate_contract_smoke.py",
    #   光子传感器新征程 PS-M0 v0 环谐振折射率传感器基线常驻门禁（2026-10-07 迁入 lda/）：
    #   8 项判据——差商互验 central vs fwd ×2 / 灵敏度正值+区间 ×2 / LOD 有限正 ×1 /
    #   Δn 符号反向探针 ×1 / 「抹平断口」S=0 ⇒ LOD=∞ 反向探针 ×1 / 主权流片链路 ×1；
    #   并落盘 GDS/报告交付物。纯 stdlib；单次现算逻辑（判据复用同一次流片链，见下）
    #   本机 @1T 实测 27.28s（3 轮 max）⇒ 入 core；timeout 300s 留 ≥11× 余量。
    #   🔴 现算去重：`selfcheck_ps_m0(rep=…)` 复用 `design_sensor_v0(out_dir=…)` 的返回，
    #   不重复跑主权流片链（DRC/LVS 单次 ~26s）——否则本 smoke 需 ~54s。
    #   🔴 债务清偿：本 smoke 原建在**仓库根**（覆盖门禁只扫 lda/ ⇒ 对它不可见、PS-M0 自检
    #   判据此前**无 CI 门禁**），本次迁入 lda/ 并接线，消除「标签≠行为」缺口。
    "run_ps_m0_smoke.py",
    #   光子传感器新征程 PS-M2 指标框架 + LOD_real 噪声模型（几何无关）常驻门禁：
    #   7 组判据——LOD_real = √(LOD_elec² + LOD_temp²)（LOD_temp 与灵敏度 S 解耦，
    #   是 PS-M2 头号物理结论）；四情景（v0_baseline / cited / degraded /
    #   bench_referenced）现算 + 口径自洽 + 反向探针。纯 stdlib，实测 <5s（无权豁免）
    #   ⇒ 入 core；timeout 120s 留足余量。
    "run_ps_m2_smoke.py",
    #   光子传感器新征程 PS-M3 灵敏度物理链对齐 + 真实波导几何 LOD 实测常驻门禁：
    #   9 组判据——对称平板 TE0 analytic 求解器（u=V·cos(u) 双解 n_eff/Γ）· Hellmann-Feynman
    #   闭式 golden（Γ_clad = 实际场 L² 分数）vs 有限差分 perturb n_clad 候选（|Δ|~1e-10）·
    #   真实灵敏度 S 喂入 PS-M2 LOD 噪声模型（S_nm_per_riu = λ·S/n_g）· LOD_real_riu 实测。
    #   纯 stdlib，实测 <0.4s（无权豁免）⇒ 入 core；timeout 120s 留足余量。
    "run_ps_m3_smoke.py",
    #   光子传感器新征程 PS-M4 生物/化学功能化与表面传感常驻门禁：
    #   14 组判据——表面灵敏度 HF 闭式 golden（Γ_adlayer=Γ_clad·(1−e^(−2γ·ds))）vs
    #   三层 TMM-FD 候选 · 倏逝穿透深度 1/γ · 体/表灵敏度比 · 谐振位移 Δλ=λ·Δn_eff/n_g ·
    #   Langmuir 平衡 θ_eq + 动力学 θ(t) 闭式⇄RK4 · de Feijter 表面质量标定（µg/cm²）。
    #   纯 stdlib，实测 <0.5s（无权豁免）⇒ 入 core；timeout 120s 留足余量。
    "run_ps_m4_smoke.py",
    #   光子传感器新征程 PS-M5 微流控/Lab-on-chip 多物理场常驻门禁：
    #   18 组判据——矩形微通道 Hagen-Poiseuille 流量（级数闭式 golden × 2D FD Poisson 红黑 SOR）·
    #   Lucas-Washburn 毛细填充长度（闭式 golden × 后向欧拉）· 圆柱微通道径向热阻（Fourier 闭式 × 1D FD）。
    #   纯 stdlib，实测 <2s（无权豁免）⇒ 入 core；timeout 300s 留足余量。
    "run_ps_m5_smoke.py",
    #   光子传感器新征程 PS-M6 规模与集成（阵列 + 读出 + 封装/对准）常驻门禁：
    #   30 组判据——密集阵列热串扰（阻尼扩散闭式 golden × 1D FD 三对角）· TIA 读出噪声底 kT/C
    #   （频域闭式 golden × 时域冲激响应数值积分）· 光纤-波导对准耦合效率（高斯重叠闭式 golden ×
    #   采样-插值重叠积分）· 阵列 pitch/密度 · 读出带宽/输入参考电流 · 1 dB 容差律 · 集成插损/帧率 ·
    #   反向探针 ×3 · 非法参数红标。
    #   纯 stdlib + numpy，实测 <1s（无权豁免）⇒ 入 core；timeout 300s 留足余量。
    "run_ps_m6_smoke.py",
    #   光子传感器征程 PS-M8 几何灵敏度半 + Q 增强 LOD 缩放（B469/B470/B471/B472 四锚）：
    #   零参 lambda 锚；golden=左本征矢 Rayleigh 商 / Q-scaling 闭式，candidate=FV-FD / lod_real 模型；
    #   四锚对齐 + 几何诚实梯度（suspended≫strip≈thinwire≈slot）+ Q 缩放单调/热漂解耦 + 反向探针 ×4 + 非法参数红标。
    #   FV 求解器需 scipy ⇒ 入 core（3.14.3 齐备）；timeout 300s 留足余量。
    "run_ps_m8_smoke.py",
    #   光子传感器征程 PS-M1/G4 传感窗口工艺层 + DRC 工艺例外 + PDK 器件：
    #   层号跨源一致 / 窗口矩形↔几何单一真源 / 端口锚↔版图 descs 逐点一致 / 窗口覆盖波导芯 /
    #   DRC 四条窗口规则 + 开窗区包封=0 被**已登记工艺例外**豁免 / 例外≠消音器护栏（缺替代规则 ⇒
    #   ValueError/RuntimeError）/ exceptions=() 可关 ⇒ 包封真判红 / 反向探针 ×4 / PDK 器件本体登记。
    #   🔴 本档零净增锚（灵敏度物理已由 B469–B471 锚定）⇒ 账本 490 不变，仅 CI core +1。
    #   纯标准库（lazy import lda_l2/lda_pdk）+ 无网络，实测 <1s ⇒ 入 core；timeout 300s 留足余量。
    "run_ps_m1_smoke.py",
    #   光子传感器征程 PS-M9（G2 器件本体）高灵敏几何器件（slot/suspended × 波导/谐振环）：
    #   几何单一真源（层号跨源一致 / descs↔geometry 同源 / 释放开孔不覆盖锚定块）/ DRC 六条新规则
    #   （狭缝走**专用**规则名，防通用 min_width 误判）/ PDK 器件本体 4 条（params 恒空）/
    #   🔴 harness  ↔ L2 真源逐键对拍 + 真源漂移反向探针 / 灵敏度如实口径
    #   （狭缝不天然高灵敏 · 10³ nm/RIU 门槛在本参数空间不可达 —— 现算 golden）/ 反向探针 ×6。
    #   🔴 本档零净增锚（灵敏度物理已由 B469–B471 锚定）⇒ 账本 490 不变，仅 CI core +1。
    #   纯标准库 + lazy import lda_l2/lda_pdk/lda_harness；golden 段需 scipy（3.14.3 齐备），
    #   实测 ~30s ⇒ 入 core；timeout 300s 留足余量。
    "run_ps_m9_smoke.py",
    #   光子传感器征程 PS-M7 WebUI 案例卡 + 客户自助设计向导门禁（/api/sensor_demo）：
    #   守「内部能力 ↔ 对外载体」真拉平 —— 面板常量必须 ≡ ps_m3 HF 灵敏度 / ps_m6 集成 /
    #   ps_m2 噪声模型 的**现算值**（漂移即红）；守诚实边界（verdict 恒 DESIGN_BUDGET ·
    #   温漂主导如实 · LLM 不进判决路径）；守嵌套块**反向完备**（含前缀归一化 + 假绿复现探针 +
    #   注入探针）；守免登录/零重计算/优雅降级/路由与面板接线/API 参考。
    #   R 节（v0.9.291）：CMR 来源闭式 —— CMR=1/δ 逐位/对照支路(δ=1⇒恰为1)/单调性/反解往返/
    #   卡内同源/解析关系 LOD_temp∝1/CMR/可达性判定/跨模块同源 B472_NOISE/三路反向探针。
    #   纯 stdlib（不 import 求解器；对拍时才 lazy import lda_l2），实测 <1s（无权豁免）
    #   ⇒ 入 core；timeout 300s 留足余量。
    "run_sensor_panel_smoke.py",
    #   计时基线「中位数化」门禁（前序未提交工作，本次随 CI 回扫补登 CORE）：
    #   6 组判据——`_aggregate_baseline` 偏斜样本 median≠首项（证非空转）· 退化样本下限 ·
    #   perf_baseline schema 存活 · `_write_baseline` monkeypatch 集成（样本池完整）。
    #   纯函数 + monkeypatch，实测 <0.5s（无权豁免）⇒ 入 core；timeout 120s 留足余量。
    "run_perf_bench_median_smoke.py",
    #   量子传感器芯片征程 QS-M0（NV 色心磁强计基线）：
    #   守「先能设计出来」的起点 —— 自旋哈密顿量（D=2.87GHz 零场劈裂）/ Zeeman 劈裂闭式
    #   Δf=2γeB ↔ 数值（按 ms 标签定位，非首末特征值）/ Ramsey 相位 φ=2πγeBτ / 对比度与
    #   信号 / 灵敏度 η=δB·√T*（T/√Hz 白噪声口径，**禁止**与线宽受限 LOD 混比）/
    #   散粒噪声极限闭式 ↔ 数值 / 设计函数 v0 = 0.847 nT/√Hz / 反向探针（零对比度 ⇒ 抛异常）。
    #   🔴 本档净增 1 锚（B473 = η 灵敏度误差传递，strict_independent，rel=2.43e-05）⇒ 账本 490→491。
    #   纯 numpy（闭式 + 数值特征值，无 scipy 泄漏），实测 <2s ⇒ 入 core；timeout 300s 留足余量。
    "run_qs_m0_smoke.py",
    # run_qs_m1_smoke.py —— QS-M1 灵敏度 FOM 体系（量子传感器芯片征程 · 吃狗粮 v2）。
    #   覆盖：统一口径 η=δB·√T 自检 + 口径反向探针（混入线宽受限 LOD 必被拒）/
    #   双路径一致（T2* 路径 ↔ 线宽路径）/ 单调性（T2*/C/n_ph）/ 情景序（degraded 劣于
    #   baseline、cited 优于 baseline）/ 反向探针（零对比度、零光子率发散；零线宽抛异常）/
    #   暗计数只劣化 + **锚接线复核**（B474 入账 + 严格独立 + 候选有响应，防 QS-M0
    #   「账本登记了但候选没接上」的静默漏）。
    #   🔴 本档净增 1 锚（B474 = 线宽 FOM 路径，strict_independent，rel=2.77e-06）⇒ 账本 491→492。
    #   纯 numpy（无 scipy 泄漏），实测 <2s ⇒ 入 core；timeout 300s 留足余量。
    "run_qs_m1_smoke.py",
    # run_qs_m2_smoke.py —— QS-M2 退相干 + 多源噪声（量子传感器芯片征程 · 吃狗粮 v3）。
    #   覆盖：回波方差 ≤ FID / DC 阶数（回波四阶 1/32、FID 二阶 1）/ CPMG 滤波函数 DC 归零 /
    #   四源合成口径（baseline==纯光子散粒、η_real≥任一分量）/ 单调性（realistic 劣于
    #   baseline、DD 优于 baseline）/ 反向探针 5 项（零对比度发散、负 T₂ 抛异常、零脉冲
    #   抛异常、**DC 阶数判别力**、**微波零抖动口径**）+ **锚接线复核**（B475 入账 +
    #   严格独立 + 候选有响应，防「账本登记了但候选没接上」的静默漏）。
    #   🔴 本档净增 1 锚（B475 = 自旋回波相位方差，strict_independent，rel=2.54e-09）⇒ 账本 492→493。
    #   纯 numpy（无 scipy 泄漏），实测 <2s ⇒ 入 core；timeout 300s 留足余量。
    "run_qs_m2_smoke.py",
    # run_qs_m3_smoke.py —— QS-M3 灵敏度几何优化（量子传感器芯片征程 · 吃狗粮 v3）。
    #   覆盖：NA 收集效率 闭式∧数值一致 / η_NA 随 NA 单调+边界 NA=1⇒1 / 收集效率随深度
    #   单调降 / 最优深度 闭式∧数值一致+确为极小点 / Purcell 计数率比 闭式∧数值一致+≥1 /
    #   bulk 对照 ∈(0,1] / 反向探针 5 项（NA 越界抛异常、负深度抛异常、**错模型被判红**、
    #   **β=0 无增强**、**κ=0 发散**）+ **锚接线复核**（B476/B477 入账 + 严格独立 +
    #   候选有响应，防「账本登记了但候选没接上」的静默漏）。
    #   🔴 本档净增 2 锚（B476 = 最优色心深度，rel=3.62e-08；B477 = NA 立体角收集效率，
    #   rel=3.83e-06；均 strict_independent）⇒ 账本 493→495。
    #   纯 numpy（无 scipy 泄漏），实测 <2s ⇒ 入 core；timeout 300s 留足余量。
    "run_qs_m3_smoke.py",
    # run_qs_m3b_smoke.py —— QS-M3b 量子传感专用 PDK 器件本体（NV 柱/腔/天线）（吃狗粮 v3）。
    #   覆盖：三器件几何/版图可生成 / 🔴 柱高 = qs_m3 最优深度 d*（现算）**同源对拍** /
    #   腔壁厚与柱基底外扩**派生量由主参数算出** / 单位口径 µm（防 nm 当 µm 口径错） /
    #   三器件默认档 DRC 全 PASS / 层号跨源一致 / **无释放层**（非悬浮膜） /
    #   **既有 PS-M9 四器件零影响** / 新规则入 CHECK_RULES / **10 条反向探针各自必红
    #   且红在期望规则**（柱径/柱高/锥角/柱间距/基底外扩/锚定/腔壁厚/腔孔/天线间距/线宽）。
    #   🔴 本档**零净增锚**（器件本体里程碑：柱高与 QS-M3 同源、Purcell 与 B18 同物理量）
    #   ⇒ 账本 495 不变，只 +1 条 CI core 门禁（311→312）。**36 判据**（实测 ~2.5 s ⇒ 纳
    #   `run_webui_pm_render_path_smoke._W10_EXTRA` 对照面，令 README 顶行判据数由机器守）。
    #   纯 numpy（无 scipy 泄漏）⇒ 入 core；timeout 300s 留足余量。
    "run_qs_m3b_smoke.py",
    # QS-M4（v0.9.221 · G6 阵列/集成）：量子传感器 **2×N 磁力计阵列** 门禁 —— 阵列布局
    #   （复用 QS-M3b NVPillar 单器件本体 + 每行馈线）+ 磁偶极近场串扰 X=(d_crit/r)³
    #   （闭式 ∧ 数值点偶极积分）+ 多通道读出 FDM mux（思路复用 sc_readout_mux/D-140）
    #   + 梯度计 CMRR=20log₁₀(1/ε) + 阵列 DRC/LVS + 7 道反向探针。
    #   🔴 **净增 4 道锚**（B478 串扰系数 / B479 串扰恶化倍率 / B480 CMRR /
    #   B481 梯度灵敏度）⇒ 账本 495→499，CI core 312→313。**37 判据**（纳
    #   `run_webui_pm_render_path_smoke._W10_EXTRA` 对照面，令 README 顶行判据数机器守）。
    #   纯 numpy（无 scipy 泄漏）⇒ 入 core；timeout 300s 留足余量。
    "run_qs_m4_smoke.py",
    # QS-M5（v0.9.222 · G7 标定/读出闭环）：量子传感器 **闭环标定 + 动态范围** 门禁 ——
    #   微波频锁（ODMR 线型 闭式 ⇄ 时域 FID 数值变换 + 鉴别器零点/反号 + 闭环收敛
    #   gain=1 一步 / gain=0.9 几何）+ 磁场闭环标度自标定（两点法 ⇄ 全跨 LSQ）+
    #   动态范围（噪声底 ∝√(1/τ) + 线性上限 ∝w + DR 定义 + AC 灵敏度 ∝√Δf）。
    #   🔴 **净增 3 道锚**（B482 频锁鉴别器中心斜率 / B483 磁场标度因子自标定 /
    #   B484 AC 灵敏度带宽折算）⇒ 账本 499→502，CI core 313→314。**36 判据**（纳
    #   `run_webui_pm_render_path_smoke._W10_EXTRA` 对照面，令 README 顶行判据数机器守）。
    #   纯 numpy（无 scipy 泄漏）⇒ 入 core；timeout 300s 留足余量。
    "run_qs_m5_smoke.py",
    # QS-M6（v0.9.223 · G8 超导量子器件物理）：量子传感器 **超导 SQUID 磁力计** 门禁
    #   （第二腿）—— 约瑟夫森 RCSJ 结（I_s=I_c·sinδ + Ambegaokar–Baratoff 闭式 +
    #   ω_p∝√I_c + β_c + RCSJ 积分器锁定/逃逸 + 0.99/1.01I_c 翻转）+ SQUID 环路
    #   I_c(Φ) 磁通调制（f=0/0.5/周期 + 闭式⇄相位扫描 + 转导闭式⇄数值差分 + 有效面积）
    #   + 磁通噪声→磁场灵敏度（Johnson S_I ∝T、∝1/R + 闭式 S_Φ⇄MC + 标度律 + B_N）。
    #   🔴 **净增 3 道锚**（B485 I_c(Φ) 磁通调制 / B486 磁通-电压转导 ∂I_c/∂Φ /
    #   B487 磁场灵敏度谱密度 B_N）⇒ 账本 502→505，CI core 314→315。**约 40 判据**
    #   （纳 `run_webui_pm_render_path_smoke._W10_EXTRA` 对照面，令 README 顶行判据数机器守）。
    #   纯 numpy（无 scipy 泄漏）⇒ 入 core；timeout 300s 留足余量。
    "run_qs_m6_smoke.py",
    # QS-M7（v0.9.224 · G9 超导量子传感优化）· SQUID 性能冲刺（噪声优化）：
    #   A 磁通聚焦变压器有效面积（washer 电感 L≅1.25µ0d + 闭式分压比⇄离散 Neumann
    #   互感重建 + 粗网格残差放大 + γ↑⇒A_eff↑ + 阻抗匹配最优 + 增益>1）+ B 亚微米结
    #   噪声（Johnson S_I ∝T、∝1/R + 闭式 S_Φ,opt⇄MC + A-B 乘积 + R_n 抬升饱和）
    #   + C 优化后磁场灵敏度（闭式 B_N,opt⇄MC+数值互感 + 优化增益>1 + 低温更优 + 情景表）。
    #   🔴 **净增 3 道锚**（B488 磁通聚焦变压器有效面积 A_eff / B489 亚微米结噪声谱密度
    #   S_Φ,opt / B490 优化后磁场灵敏度 B_N,opt）⇒ 账本 505→508，CI core 315→316。**28 判据**
    #   （纳 `run_webui_pm_render_path_smoke._W10_EXTRA` 对照面，令 README 顶行判据数机器守）。
    #   纯 numpy（无 scipy 泄漏）⇒ 入 core；timeout 300s 留足余量。
    "run_qs_m7_smoke.py",
    # QS-M8（v0.9.225 · G10 WebUI 量子传感面板 = 量子传感器征程**收官档**）：
    #   把 QS-M0…QS-M7 的九档建模能力，在首页露成**只读案例卡** `#sec-qsensor` +
    #   GET `/api/qsensor_demo`（免登录 · 零重计算 · 不进 HEAVY_POST_PATHS），
    #   三入口面齐备（首屏 `#wbCaseBar` / hash 深链 `CASE_MAP` / 运行按钮 → `renderQsensor`）。
    #   A 模块自检（`qs_case.run_selfchecks` 12 项）· B **跨源一致性**（面板快照常量 ≡
    #   `qs_m0`…`qs_m7` **现算值逐位**：腿 A 五情景 η 7 项 / 几何 11 项 / 阵列 9 项 /
    #   标定 7 项 / SQUID 基线 7 项 / 性能冲刺 15 项 + 闭式镜像 2 项 + **九档模块自检项数
    #   逐一对照**（手写数字机器对照））· C 6 条 in-process 突变探针（诚实边界删条 /
    #   verdict 冒充 ACCEPT / 两腿快照漂移 / 缺口粉饰 / 自检项数谎报）· D 嵌套块**反向完备**
    #   （13 个展示块 + 前缀归一 + **假绿复现探针** + 注入探针 + 抹引用探针）· E 免登录 /
    #   零重计算（ast 遍历真实 import）· F 路由 + 三入口面 + div 配平 + API 参考 ·
    #   K 自入 CI。**46 判据**。⚠️ **不纳 `_W10_EXTRA` 对照面**（实测 ~21 s，纳之会令
    #   `run_webui_pm_render_path_smoke` 宿主余量跌破 3× 目标档）⇒ README 顶行**不声明**
    #   其判据数（属诚实边界）；CI core 316→317，账本 508 不变（案例卡**零净增锚**）。
    #   纯 numpy + lazy import（无 scipy）⇒ 入 core；timeout 300s 留足余量。
    "run_qs_panel_smoke.py",
    # QS-M9（v0.9.226 · G11 多物理场量子传感整合 = 量子传感器征程**收官档**）：
    #   开 **第三条腿 · 光泵原子磁力计（OPM / SERF）**（碱金属气室 + 泵浦/探测光路 +
    #   磁场线圈 · 光-自旋-磁-热-几何五场耦合）。A 五链物理（光抽运 R_op/P∞ · FID 闭式⇄RK4 ·
    #   气室密度闭式⇄梯形 · 光路透过率闭式⇄RK4 · SERF 灵敏度量级/单调/归一自洽 · 线圈闭式）·
    #   B **跨源一致性**（模块闭式/数值候选 ≡ 锚核 `_batch_b47_numeric` **逐位**）·
    #   C **判据 D 扫描**（三锚残差严格单调收敛 · 非代数恒等）· D **三锚接线复核**
    #   （B491–B493 入 DEFS · strict_independent · 残差非零 · tol 读自 DEFS · 默认=网格末端 ·
    #   键集 ⊆ 形参集）· E 反向探针 6 条 · F 多物理场整合（三腿同口径对照 / SOTA 对照比 /
    #   五情景 / 签核）· G 自入 CI + golden 分派 + BENCHMARK_ORDER + `_PHYSICAL_LAW` ·
    #   H 模块自检直连。**39 判据**（纳 `run_webui_pm_render_path_smoke._W10_EXTRA` 对照面，
    #   令 README 顶行判据数机器守 · 实测 ~0.91 s 属便宜档）。🔴 **净增 3 道锚**（B491 自由进动横向极化 /
    #   B492 碱金属饱和蒸气数密度 / B493 泵浦光 Beer–Lambert 透过率）⇒ 账本 508→511，
    #   CI core 317→318。纯 numpy（无 scipy 泄漏）⇒ 入 core；timeout 300s 留足余量。
    "run_qs_m9_smoke.py",
    # QS-M3c（v0.9.227 · G5 量子传感 PDK 腔几何 · 腔 QED 物理链）：把 QS-M3 链④ Purcell
    #   因子 F_P=4g²/(κγ₁) 的三个输入量（腔品质因子 Q=ω/κ / 有效模体积 V_eff=A·8a/15 /
    #   单光子耦合 g=(μ/ħ)√(ħω/(εV_eff))）拆成**方法学独立可证伪锚**（B494 腔 Q / B495 V_eff /
    #   B496 单光子耦合 g · 三锚全判 strict_independent）。A 三链物理（Q 闭式⇄RK4 能量衰减反解 ·
    #   V_eff 闭式⇄中点求积 · g 闭式⇄数值场能积分）· B **跨源一致性**（模块闭式/数值候选 ≡
    #   锚核 `_batch_qs_m3c_numeric` 逐位）· C **判据 D 扫描**（三锚残差严格单调收敛 · O(h⁴) ·
    #   非代数恒等）· D **三锚接线复核**（B494–B496 入 DEFS · strict · 残差非零 · tol 读自 DEFS ·
    #   默认=网格末端 · 键集⊆形参集）· E 反向探针 6 条 · F 物理整合（finesse 两式 / cooperativity
    #   约定因子 2n / Purcell FOM / 签核）· G 自入 CI + golden 分派 + BENCHMARK_ORDER + `_PHYSICAL_LAW`
    #   · H 模块自检直连（17 项）。**31 判据**（纳 `run_webui_pm_render_path_smoke._W10_EXTRA`
    #   对照面，令 README 顶行判据数机器守 · 实测 ~0.6 s 属便宜档）。🔴 **净增 3 道锚**
    #   （B494 腔品质因子 Q / B495 有效模体积 V_eff / B496 单光子耦合 g）⇒ 账本 511→514，
    #   CI core 318→319。纯标准库（无 numpy/scipy 泄漏）⇒ 入 core；timeout 300s 留足余量。
    "run_qs_m3c_smoke.py",
    # J1 量子纠错征程（QEC）· M0+M1 落地配套：解码器能力门禁（非账本锚，能力验证）。
    #   覆盖 `lda_qeda.decoder` 自主 Union-Find 解码器内核：A 两路径（MWPM↔UF）合法性（recovery 施加后
    #   综合征归零）· B 单错误 UF 与 MWPM 位级一致 · C 低误码率 UF↔MWPM 逻辑判决逐例一致（高率次优分歧
    #   属预期不判红）· D 跨源一致（decode_pair 确定性 + 入口等价）· E 主权纪律（仅 numpy+标准库，不借
    #   networkx/商业求解器）· R1 反向探针证 gate 非真空绿。**10 判据**。净增解码器能力（M1 主项 G_Q9），
    #   不增账本锚（B497–B499 标量闭式锚由 harness 另判）。numpy 可用（解码器依赖）⇒ 入 core；
    #   timeout 300s 留足余量。CI core 319→320。
    "run_j1_qec_smoke.py",
    # J2 超导 Transmon QPU 征程（物理比特层 L2）· M0/M1 落地配套：物理错误模型 + J1↔J2 复利闭环
    #   能力门禁（非账本锚，能力验证）。覆盖 `lda_qeda.physical_error_model`（单比特门退相干极限
    #   闭式 F=(3+2e^{−t/T2}+e^{−t/T1})/6 ⇄ Bloch 向量 Lindblad RK4 数值对拍 + T1/T2/Tφ 一致性 +
    #   去极化参数口径 + S 铁律① 频率限带守护）+ `lda_qeda.j2_to_j1_calibration`（J2 物理错误率→
    #   J1 逻辑错误率标定闭环 + 阈值下余量 + J1→J2 硬指标）+ R1/R2 反向探针。
    #   **46 判据**（v0.9.268 起 15 → F/G 节 28 → H 节 37 → **v0.9.301 I 节 46**：
    #   线路级量子态演化 9 条，`J2-G-Cb` 闭合 —— 空线路恰 1 / 演化器⇄闭式 5 档×2 态 /
    #   两级双闭式 / 「Π门保真度」系统性偏低 6 组 / 参数化混用差 (1−p)/6 / AD 态依赖 / AD 串联律 / 反向探针）。
    #   🔴 单比特门保真度已由既有账本锚 B10 全权覆盖（v0.9.24 已含 Lindblad 候选）⇒ 本批**不新增
    #   账本锚**（同源体检：三者全同 = 只是换名）；净增价值为 J1↔J2 复利闭环桥。numpy 可用 ⇒ 入 core；
    #   timeout 300s 留足余量。CI core 320→321。
    "run_j2_qpu_smoke.py",
    # J2 收官（v0.9.234）· WebUI J2 面板落地的常驻护栏（**J2 章程 §2.4/§3-M4 强制交付项**：
    #   M0–M4 四档后端做完了、面板全档漏交付且落地记录未披露 ⇒ 本版补做）：
    #   覆盖 `lda_webui/j2_case.py`（只读 GET 案例卡）+ `index.html` 的 `sec-j2` 面板 +
    #   `/api/j2_qpu` 路由。A 前端接线（onclick/DOM 契约/首屏直达/十段/抽屉映射）·
    #   B 取值路径存在性（82 条引用逐条解析）· C 反向完备（17 顶层键 / 8 嵌套块 /
    #   5 个 `[]` 项目块 / 零豁免）· D 🔴 **跨源一致性**（10 组物理量逐值对拍真源：
    #   单比特门错误率 / CR 门时间+耦合 / 两比特门错误率 / 残余 ZZ / 读出 SNR+误判率 /
    #   QPU 预算 3 量+签核 / 杂散 ZZ 常量副本 / λ₂ 闭式⇄Krylov / 拓扑嵌入+资源 /
    #   J1↔J2 **去极化口径**标度）· E 🔴 里程碑 `gate` 机械对照（`run_j2_qpu_smoke`
    #   实跑 37 PASS 按**判据字母带** A–E+R/F/G/H 分档 == 卡内逐档 gate ∧ 模块自检实跑和
    #   54 == span.module_selfchecks）· F 真实性护栏（verdict=DESIGN_BUDGET / 边界关键词 /
    #   路由登记 ∧ 不在 HEAVY_POST_PATHS / 顶层 import 白名单 / 缺口未闭合 / 自入 CI）·
    #   G 突变探针 19 条 + 条数自洽。**55 判据**（v0.9.300 订正：注释原写 **53**，
    #   实跑一直是 **55** —— 又一处「两处表示、无人对拍」的陈旧漂移；判据数本身未变，只改注释。纳
    #   `run_webui_pm_render_path_smoke._W10_EXTRA` 对照面，令 README 顶行判据数机器守）。
    #   不增账本锚（纯 WebUI 落地）；CI core 321→322。
    "run_webui_j2_render_path_smoke.py",
    # J3 量子测控与读出征程（Layer 3 测控闭环层 · 缺口 G-CTRL*）· M0/M1 落地配套：
    #   时域驱动脉冲 + DRAG 泄漏抑制 + 测控闭环能力门禁（**净增账本锚 B510/B511**）。
    #   覆盖 A 🔴 B510 广义 Rabi 时域布居（RWA 常矩阵**精确解析闭式**
    #   (Ω²/Ω_R²)sin²(Ω_R t/2) ⇄ 时域 TDSE 四阶 RK4）+ B 🔴 B511 三能级 transmon 驱动泄漏布居
    #   （特征多项式 λ³−αλ²−(3Ω²/4)λ+αΩ²/4=0 的 **depressed-cubic 三角法精确谱闭式** ⇄ 时域 RK4）
    #   （各含：DEFS tol 内且残差 >0 非恒等 · 判据 D 残差随步数严格单调↓ O(h⁴) 粗端 >1e-12 ·
    #   反自证桩 · 反向探针 · 防回退候选键）+ C 三能力层常驻自检（`pulse_library` /
    #   `qubit_dynamics` / `control_closed_loop`）+ D 🔴 **能力层↔账本锚同物理律**
    #   （rabi_population ≡ B510 · qutrit_leakage ≡ B511）+ **测控闭环可用性**
    #   （`control_loop_report()` 默认 ACCEPT ∧ 反向 SNR⇒REJECT ∧ **捕获范围守卫**：θ₀>π 显式 diverged
    #   不静默溢出）+ E 🔴 跨模块口径同源（读出误判 ½erfc(SNR/√2) ≡ D-47 `readout_fidelity.eps` 逐位）
    #   + tol 三表一致 + 零量子 SDK 机械核。**21 判据**。numpy 可用 ⇒ 入 core；
    #   timeout 默认 300s 留足余量（实测 ~14s）。CI core 322→323。
    "run_j3_ctrl_smoke.py",
    # ---- v0.9.236（J3 征程 M2+M3+M4 收官 + WebUI J3 面板）----
    #   `run_webui_j3_render_path_smoke.py`：J3 案例卡渲染路径门禁（前端 renderJ3 取值路径
    #   存在性 + 反向完备 C1/C2 + 跨源逐值对拍 D1–D7 + 判据数自洽 E1 + 红线 F1–F7 + 突变探针 G1–G11）。
    #   与 `run_webui_j2_render_path_smoke.py` 并列（同范式）；numpy 可用 ⇒ 入 core；
    #   timeout 默认 300s 留足余量（实测 ~20s，含实跑 run_j3_ctrl_smoke 子模块）。CI core 323→324。
    "run_webui_j3_render_path_smoke.py",
    # ---- v0.9.237（J4 量子传感系统集成征程 · M0 多参数传感）----
    # J4 量子传感系统集成征程（Layer 4 传感系统 · 缺口 G-QSYS*）· M0 落地配套：
    #   多参数 NV 传感的交叉灵敏度解耦能力门禁（**净增账本锚 B515**）。覆盖
    #   A 🔴 B515 多参数解耦温度分量 τ̂（4×4 灵敏度方程 S·x=b 的 **Cramer 闭式解析反演**
    #   【行列式按第一行 Laplace 展开 → 3×3 余子式手写展开】⇄ **Landweber 迭代解耦**
    #   【固定最优步长 τ*=2/(λ_min+λ_max) 的梯度下降最小二乘】）—— DEFS tol 内且残差 >0
    #   非恒等 · 判据 D 残差随迭代步数严格单调↓（**几何收敛**：等差扫描格 ⇒ 比值恒定
    #   ~36.8 = ρ^{−64}，粗端 >1e-12 显著放大）· 反自证桩（coupling 扰动有响应）·
    #   **反向探针用离散参数 k**（coupling 扰动会同时改 golden 与候选、残差仍 <tol ⇒
    #   物理参数扰动不能证明可证伪；只有收敛未达标的粗档 k=64 才使残差浮出 tol 之上）
    #   · 防回退候选键 + B 能力层 `qs_j4_multiparam` 常驻自检 + C 🔴 **能力层↔账本锚同物理律**
    #   （`_C` ≡ `_C_MP` 逐位 · Cramer 解 ≡ golden 逐位 · Landweber ≡ 候选逐位）
    #   + D 三表/默认档一致（tol ≡ DEFS · 默认档 = 扫描格末端）+ E 零量子 SDK 机械核。
    #   **12 判据**。numpy 可用 ⇒ 入 core；timeout 默认 300s 留足余量（实测 ~0.6s）。
    #   CI core 324→325。
    "run_j4_multiparam_smoke.py",
    # J4 案例卡渲染路径门禁（v0.9.237 · J4 征程 M4 收官配套）：
    #   A 前端接线 3 + B 取值路径 1 + C 反向完备 1 + D 跨源逐值对拍 4 + E 判据数自洽 1
    #   + F 红线 3 + G 突变探针 4。**17 判据**（含实跑 `run_j4_multiparam_smoke` 子模块 1 次
    #   做判据数自洽 + 跨源对拍 `qs_j4_*` 四模块与账本锚 B518 现算值）。
    #   numpy 可用 ⇒ 入 core；timeout 默认 300s 留足余量（实测 ~1.2s）。CI core 325→326。
    "run_webui_j4_render_path_smoke.py",
    # J5 量子网络与接口征程门禁（v0.9.238 起 · 四锚 B519/B520/B521/B522 + 七能力层）：
    #   A 锚项 11×4（四锚遍历：DEFS tol 内 · 残差 >0 非恒等 · 判据 D 单调 + 比值形态趋向标称阶
    #   · 动态范围 ≥1e4 · 反自证桩 · 防回退候选键 · 🔴 反向探针打**离散参数 n** · 纪律佐证 · n=0 必抛）
    #   + B 能力层 11（`qnet_channel` 14 + `qnet_distribution` 10 + `qnet_source` 8 + `qnet_repeater` 20
    #     + `qnet_transducer` 16 + `qnet_classical` 14 + `qnet_system` 20 + `qnet_swap` 13
    #     + `qnet_throughput` 12 + `qnet_indistinguishability` 10 + `qnet_thermal_noise` 16 自检）
    #   + C 跨模块同源 8（分发/信道 ≡ B519 golden 逐位 · 源 ≡ B520 · 中继 ≡ B521 · 换能 ≡ B522 ·
    #     经典接口 ≡ `qs_m2.cpmg_filter` 复用对拍 · 总装六段 ≡ 六能力层）
    #   + D 三表/默认档一致 3 + E 零量子 SDK 机械核 1
    #   + F M4 净增 0 登记核验 3（避让表 3 条 · 负结果取证 3 条 · 总装报告净增 0 与理由可查）
    #   + G 纠缠交换递推与纯化 9（v0.9.292 订正组合律：自检 13 项 · **分段不改保真**七档逐位同值 ·
    #     总装同源 · 旧口径是下界且比值 == 解析预测 · 对照支路三条 · DEJMPS p=1/p=0 两条 ·
    #     临界点代回 9p²−7p+1==0 且 F≈0.6919 · 「p'>p」≠「纯化有用」· 反向探针）。
    #   + I N 段端到端吞吐 9（v0.9.294 G-QNET-3：自检 12 项 · **N=1 ⇒ G 恰为 1** ·
    #     N*≡β 解析 ∧ 一阶条件 · G(N*) 双邻域极大 · 🔴 绝对量级锚点 β≈4.605/N*=5/G∈[7.5,8.5] ·
    #     两侧单调 · 解析式 vs 整数解 <1% · 🔴 旧口径未被改且差 6.74× 并列披露 · 反向探针）。
    #   + J 源不可分辨性 8（v0.9.295 G-QNET-2：自检 10 项 · 🔴 **σ₁=σ₂ 逐位退化**到 qnet_source ·
    #     多光子两端点 g²=0⇒不变/g²=1⇒0 · σ 失配与时延双单调 · 🔴 绝对量级锚点 · 通式真区分不对称 ·
    #     反向探针（ω 项丢因子 2 ⇒ 退化判据必红））。
    #   + K 换能热噪声 10（v0.9.296 G-QNET-4：自检 16 项 · 🔴 n_th=0 **逐位退化**到既有量子极限 ·
    #     n+½ ≡ ½coth(T_q/2T) 双路径 · T=T* ⇒ n_th=½ ∧ **精确 ½ 处 n_add 逐位翻倍** ·
    #     设计约束反解往返两档 · 🔴 绝对量级锚点 · 双侧单调 · 🔴 **r≡2n_th 与 η 无关**（比值盲区写成判据）·
    #     设计点分诊（此处绑定约束是 η 不是温度）· 反向探针）。
    #   **102 判据**。numpy 可用 ⇒ 入 core；timeout 默认 300s 留足余量（实测 ~1.3s）。
    "run_j5_qnet_smoke.py",
    # v0.9.242（J5 M4）：J5 量子网络与接口**链路级** WebUI 面板渲染路径门禁
    #   （`sec-j5` 三入口面 + `GET /api/j5_qnet` + 六段跨源逐值对拍 + M4 净增 0 诚实呈现）。
    #   **20 判据**。纯标准库 + 一次子进程调 `run_j5_qnet_smoke`（实测 ~1.5s）。CI core 327→328。
    "run_webui_j5_render_path_smoke.py",
    # v0.9.261（D1 M4）：D1 光-量异质集成**设计预算**面板渲染路径门禁
    #   （`sec-d1` 三入口面 + `GET /api/d1_hetero` + 五段跨源逐值对拍（阵列孔径 ≡
    #   `qnet_hetero_array` · DMM/Debye/h_K/R_K ≡ `hetero_thermal`）+ **两条负结果如实呈现**
    #   （M1/M2 均 NOT_ANCHORABLE 且各带 ≥3 证据）+ 4 道突变探针）。**20 判据**。
    #   纯标准库 + 一次子进程调 `run_v2d1_smoke`（实测 ~0.9s）。**CI core 337→338**。
    "run_webui_d1_render_path_smoke.py",
    # v0.9.243（K0）：量子赛道**一期未结项台账**常驻门禁（闭环缺口 G-K-1）。
    #   受跟踪生成物三件套（子进程重跑 ≡ 磁盘台账 · 幂等 · LF only）+ 反向探针 3 道
    #   + 快照 ≡ 现算 + 证据现算对拍。**29 判据**（v0.9.247 补 E8 · G-K-6）。纯标准库 + 两次子进程调生成器（实测 ~1.5s）。
    #   CI core 328→329。
    "run_k0_audit_smoke.py",
    # v0.9.244（K1）：协同度**两口径断口结算**门禁（缺口 G-K-2 · A 金级）。
    #   结算面字段/并报 + 闭式恒等式机器精度 + 消费侧并报兑现 + 旧错误等式纠正
    #   + 「抹平断口必红」反向探针 4 道。**23 判据**。纯标准库 + 纯 math（零 numpy/scipy）。
    #   CI core 329→330。
    "run_k1_cooperativity_settlement_smoke.py",
    # v0.9.245（K2）：J1 量子纠错案例卡 WebUI 渲染路径门禁（补齐 G-K-4 六层面板）。
    #   `sec-j1` 三入口面 + `GET /api/j1_qec` + 7 项**跨源逐值对拍**（j1_case ≡ lda_qeda 真源）
    #   + 突变探针 3 道。**21 判据**。纯标准库（AST 断言零重计算）。
    #   CI core 330→331。
    "run_webui_j1_render_path_smoke.py",
    # v0.9.246（K3）：跨档复用常量表门禁（闭环 G-K-5「上游改档下游静默漂移」）。
    #   AST 独立重扫 47 站点（20 跨档）· const 值现算 · 接口签名现算 · 消费侧一致性 ·
    #   反向探针 4 道。**22 判据**。纯标准库 + 一次子进程调生成器（实测 ~1s）。
    #   CI core 331→332。
    "run_k3_cross_stage_smoke.py",
    # v0.9.247（K4）：门禁×锚覆盖矩阵（闭环 G-K-6「覆盖盲区无下限棘轮」）。
    #   🔴 v0.9.258（BL-M4）：L2 口径升「文本 ∪ manifest」⇒ L2 520 / 盲区 18（18 条不可接）·
    #   新增 M1–M3（manifest schema / 门禁⊆CORE ∧ 锚⊆账本 / coverage≡gate_manifest 两副本）
    #   + C7（L2 ≡ 文本∪manifest）+ E5（删 manifest 一条必红）⇒ **30 判据**；
    #   ratchet 只升不降 + 硬编码下限防下调（_HARD_L2_MIN 123→520）· 反向探针 5 道。
    #   CI core 332→333（成员数不变）。
    "run_k4_coverage_smoke.py",
    # v0.9.248（K5）：量子赛道六层总览渲染路径门禁（闭环 G-K-7 对外入口）。
    #   `sec-qtrack` 三入口面 + `GET /api/qtrack` + 48 锚 100% 覆盖断言 +
    #   与 K4 矩阵**独立对拍** + 突变探针 3 道。**21 判据**。
    #   🔴 案例卡**只用 stdlib + 读受跟踪 JSON**（禁 lda_harness.benchmarks，生产无 scipy）。
    #   CI core 333→334。
    "run_webui_qtrack_render_path_smoke.py",
    # v0.9.250（CF-M0）：码族参数律门禁（闭环 G-CF-1 · 🔴 **净增 0 锚**）。
    #   A 能力层 6（闭式 vs **独立 GF(2) 图枚举**）· B **不可锚锁** 5（残差恒 0.0 /
    #   ANCHORABLE=False / 未登记进锚定义 / Richardson 残差 0.0 / C3 杀手）·
    #   C 反向探针 4 · D 红线 2。**17 判据**。纯标准库（不 import numpy）。
    #   🔴 负结果机器化：任何人把码族参数当锚登记 ⇒ 本门禁必红。CI core 334→335。
    "run_cf_code_family_smoke.py",
    # v0.9.251（BL-M0）：盲区锚判据有效性门禁（闭环 G-BL-1 · **不加锚**）。
    #   A 台账三件套 3 · B 逐锚硬断言 4 · C 缺陷登记面锁死 6 · D 注入探针 3（**现算**）·
    #   E 披露口径棘轮 + 可复现锁 5 · F 红线 3 · **G 候选方法学升级核验 33** ·
    #   **H 不可收紧登记面 + tol 棘轮 4** · **H5 跨平台余量 5** · **B31 结清 2** ·
    #   **H6 余量不足披露 3**。**71 判据**。
    #   🔴 不隐藏缺陷：注入0 5 条 + 相消 1 条显式登记 + 条数棘轮。
    #   🔴 v0.9.252（BL-M1）：`B82` 结清（零残差 1→0）⇒ 新增 G 组（4 项）⇒ 24→28 判据。
    #   🔴 v0.9.253（BL-M2）：同族 7 条（B65/B66/B67/B68/B81/B83/B84）换 Riccati+RK4 核 ⇒
    #   G 组扩为 **8 条逐锚 × 4 项 + 1 全局**（N 锁死≡注册实现 / 收敛趋近四阶 /
    #   resid ≤ tol/20 / **抹平必红**；结清即双撤登记）⇒ 28 → **57 判据**。
    #   同档 `run_d_criterion_smoke` 15 → **22 判据**（恒等豁免集 13 → 6，③″ 扩 8 条逐锚）。
    #   🔴 v0.9.254（BL-M2b）：14 条 tol 收紧（偏松 22→8 · 注入0 5→1）⇒ 新增 **H 组 4**
    #   （台账偏松集 ≡ 不可收紧登记面双向 / 14 条 tol 只许更严 / 不可收紧 8 条不许放宽 /
    #   B31 原样留观）⇒ 57 → **61 判据**。登记表**搬去** `lda_harness/bl_registries.py`
    #   （非门禁模块）—— 否则 K4 文本代理会把「登记」当「覆盖」，L2 124→130、体检域缩水 6 条。
    #   🔴 v0.9.255（BL-M2c）：tol→1e-16 后 resid 落到 130~579 ulp 噪声区 ⇒ 跨解释器
    #   相对差 1.5%/1.2%/10.7%（实测）⇒ 「逐值复现」失效 ⇒ 跨平台验收改判 **余量**
    #   （`tol/resid ≥ 5` ∧ ×1.15 后 ≥3×）⇒ 新增 **H5 组 5** ⇒ 61 → **66 判据**。
    #   🔴 v0.9.256（BL-M2b-1）：`B31` 裁决 —— 语义相同、差异是**乘性模型差 1.962222**
    #   （非 π/2 加性偏置），真病灶是 `tol=1.5 > |g|=0.8049` 致注入 0 必过 ⇒ tol→0.79
    #   （窗口 [0.774530, 0.804939) 几何中点）⇒ H4 改写为结清验收 + 新增 H4b/H4c
    #   ⇒ 66 → **68 判据**；`inject0` 面**首次清零**（棘轮 1→0）。
    #   🔴 v0.9.257（BL-M3）：余量不足 10 条 —— **修 2（B355/B356 候选 degree 512→1024，
    #   余量 1.535×/1.631× → 3.061×/3.257×）+ 披露 8（分类 model_offset/discretization/
    #   by_design + 书面原因）** ⇒ 新增 **H6 组 3**（台账 tight 集 ≡ 披露面双向 /
    #   kind 合法 ∧ 原因 ≥12 字 ∧ resid/tol ≤ 1.0 / 已修 2 条 margin ≥2× 且不在 tight）
    #   ⇒ 68 → **71 判据**；棘轮 `tight 10→8`。
    #   🔴 v0.9.258（BL-M4）：L2 口径升「文本 ∪ manifest」⇒ 新增 **H7 组 1**
    #   （manifest[本门禁] ≡ 本次实际断言锚集 · 运行时登记非手写 · 删一条必红）
    #   ⇒ 71 → **72 判据**。
    "run_bl_anchor_guard_smoke.py",
    # v0.9.259/260（蓝图 v2 · D1 光-量异质集成 M0+M3）：多模换能阵列平均孔径截断效率
    #   （B523 · erf 闭式 ⇄ 限窗复合 Simpson · O(h⁴)）+ Kapitza 界面热导
    #   （B524 · DMM+低温 Debye 闭式 ⇄ 内能温度中心差商 · O(ε²)）+ M1 裁决负结果锁
    #   （覆盖锚未漂移 / 哨兵名未偷登记 / 裁决面完整）+ 4 道反向探针。**28 判据**。
    # v0.9.265（蓝图 v2 · D2 QEC 码族 M0）：退极化信道 hashing 界 B525
    #   （闭式 1−H₂−p·log₂3 ⇄ 对数积分表示 + 复合 Simpson · O(h⁴) 比趋近 16）
    #   + 三类「不可锚」负结果机器化（精确组合量 / 闭式直算候选 / 阈值密度演化）。
    #   纯标准库 · 实测 ~0.3s。
    # v0.9.298（d2 两条解码器 G-V2-D2-1/2 落地）：**19 → 34 判据**。
    #   J 节 7 条 LDPC：BP（sum-product/min-sum）+ OSD-0 —— 🔴 **无环图 ⇒ BP 后验 ≡ 精确逐位 MAP**
    #     （穷举 512 模式 · 破例 0 · 最大偏差 2.2e-15）· 反向探针加边成环必破（512/512）·
    #     OSD-0 输出恒为合法码字（512/512）· 无噪极限一次迭代命中 · Hamming[7,4,3] 纠全部单错。
    #   K 节 8 条色码：Steane [[7,1,3]] 精确最小权译码 —— 闭式 P_fail=1−(1−p)⁷−7p(1−p)⁶ ≡ 穷举
    #     （max|Δ|=3.1e-16）· p=1/2 两路径**都恰为 15/16**（`==`）· 🔴 **失效 ≠ 逻辑错** ·
    #     Stab_X=8 且非零重量全为 4 · 伪阈值仅披露非锚 · **K8 判据数自洽**（原 gate_checks=13 陈旧）。
    #   实测 ~2.8s ⇒ `CI_GATE_TIMEOUTS` 的 120s 仍留足余量。
    "run_v2d2_smoke.py",
    # v0.9.266（蓝图 v2 · D2 QEC 码族 **M1**）：码族比较 / 开销 —— **裁决净增 0 锚**。
    #   四类「不可锚」负结果机器化（精确整数开销 / 拟合阈值参数 / 离散 argmin 比较 /
    #   GV 界与 hashing 界同函数）+ `sec-d2` 面板跨源逐值对拍（api ⇄ 卡 ⇄ index.html）
    #   + 复用既有锚 golden（**按 metric 名取，门禁源码零锚号**）+ 双侧反向探针。
    #   纯标准库 · 实测 ~0.2s。**13 判据**。**CI core 339→340**。
    "run_v2d2_m1_smoke.py",
    "run_v2d1_smoke.py",
    # v0.9.268（量子闭环 · 审计建议 A1）：**量子 foundry deck 限值契约层**（D-215）——
    #   把「自建规则」与「工艺厂 deck」收进同一接口：deck schema + **键集守恒**（动态取自
    #   两条 DRC 的真源 `DEFAULT_DRC_LIMITS`，不抄第二份）+ **可信等级天花板**
    #   （self_built→DESIGN_SIGNOFF / foundry_public→AUDIT_ONLY / foundry_nda→FOUNDRY_SIGNOFF，
    #   且 NDA 必须带 attestation ⇒ **防自封对外签核**）+ **元信息不进判决**。
    #   🔴 **净增 0 锚**（能力层）：自建 deck 的判决与直传 limits **逐字相同**（C 组核验），
    #   改限值必翻判（D1）、改厂名必不翻（D2）。纯标准库 · 实测 ~0.4s。**15 判据**。
    #   **CI core 340→341**。
    "run_quantum_deck_smoke.py",
    # v0.9.268（量子闭环 · 审计发现 F-1 修复）：**超导案例卡专属门禁**（D-216）——
    #   `schip_case.run_selfchecks`（12 条，docstring 自称「门禁同源调用」）此前**无任何
    #   CORE 门禁调用** ⇒ 自检是绿的但改坏不亮红。本门禁把它接进 CI，并补上对照 qchip
    #   缺失的**跨源一致性**（闭式 91 比特 ≡ `sc_topology_core` 度直方图节点数，两条独立
    #   引擎；方阵 1984 耦合 ≡ r(c−1)+(r−1)c）+ 面板接线 + 诚实边界 + 护栏。
    #   纯标准库 · 实测 ~0.2s。
    #   v0.9.299（schip G-E 封装三项落地）：**15 → 26 判据**（P 节 11 条）——
    #     🔴 TSV `v_p ≡ c/√ε_r`（相对 2.1e-14，**当场抓出我用总量 L·C 算 v_p 差 1e4×**）·
    #     🔴 凸点互感 Neumann 闭式 ≡ 二维复合 Simpson（1.2e-12）·
    #     🔴 低温衰减链**望远镜恒等式** ⇒ 整链同温时链透明（差恰 0）+ 设计结论机核（冷端在后优 6.1×）·
    #     🔴 绝对量级锚点 · 无源不放大 · 反向探针 · 🔴 **P11 不为方便去松红线**（封装层不挂进卡片）。
    #   实测 ~0.4s。**CI core 341→342**。
    "run_schip_case_smoke.py",
    # v0.9.269（量子闭环 A2）：**CPW 准静态场解 + 版图反提**（D-217）——
    #   补审计三处断点里的第一处「版图 → 器件参数**不可反提**」。新模块
    #   `lda_qeda/cpw_quasi_static.py`：保角映射闭式（AGM 椭圆积分）+ 有限衬底厚度，
    #   链路 = 版图几何 (w,g,h,εr) → (C_air, C_d, ε_eff, Z0, n_eff) → λ/4 f0。
    #   🔴 **第一次让设计输入被版图回答**：既有 CPW 锚把 n_eff 当常量 2.5，本版从几何
    #   反提 n_eff=2.4949（w=10/g=6/Si/h=500）⇒ 相对差 0.2037% 判 CONSISTENT（H1 守）。
    #   🔴 **半反提自曝**：w 真回提；g 在现有版图**无共面字段**（地建在 y=±gj 上下方）
    #   ⇒ gap_source=ground_gap_equiv + caveat 明标，拿不到即 ok=False 不猜（G1–G3）。
    #   🔴 **不凑假锚**：均匀网格 FDM 实测 dx≈2.7 µm vs g=6 µm ⇒ 相对误差 55% 且随加密
    #   不单调 ⇒ ANCHORABLE=False + 候选实测 + 重评条件（Z1）。**净增 0 锚**。
    #   纯 stdlib+numpy · 实测 ~0.3s。**15 判据**。**CI core 342→343**。
    "run_cpw_quasi_static_smoke.py",
    # v0.9.270（量子闭环 A3）：**容错编译层**（D-218 · 能力层 + **整数恒等判据**）——
    #   补审计三处断点里的最后一处「逻辑 → 物理编译层整域空白」（transpile/magic_state
    #   此前全仓 0 命中）。链路：逻辑线路 → 门集闭包 → 布局 → BFS 最短路路由（SWAP 展开
    #   3 CX）→ ASAP 分层 → 资源报告。
    #   🔴 **按 D3 裁决施工：不接浮点保真**（编译后总保真两实现只差 3–53 ulp，而跨平台
    #   判据线 1e4·ulp），改判**七条整数/集合恒等式**：I1 门计数守恒 · I2 距离恒等 ·
    #   I3 置换复原 · I4 同层不冲突 · I5 覆盖守恒 · I6 边上合法 · I7 T 态平衡。
    #   🔴 **跨模块对拍**：资源 `2d²−1` ≡ `surface_code.rotated_surface_code(d)` 的
    #   `n_data+n_stab`（d=3/5/7 逐点）。🔴 **拓扑无关**：grid 与 heavy-hex（maxDeg=3）都过。
    #   **净增 0 锚**（四类判死机器化进 why_not_anchored）。纯 stdlib · 实测 ~0.2s。
    #   **16 判据**。**CI core 343→344**。
    "run_ft_compiler_smoke.py",
    # v0.9.271（量子征程续行 A2）：**λ/4 正/反闭式的量纲与往返**（D-219）——
    #   修审计续行勘察挖出的确定 bug：`sc_readout_mux.resonator_freq_ghz` 把长度转成 m
    #   与 µm/s 混除 ⇒ **结果偏 1e6 倍**（5 GHz 腔 5879.5617 µm 回代得 5e6 而非 5.0）。
    #   🔴 它能潜伏是因为**全仓零引用** ⇒ 344 道门禁无一覆盖 = 「死函数⇒自由腐烂」。
    #   修法 `v_ph/(4.0*length_um)/1e9`；并把它接进 `run_selfchecks` ⑦b（生产路径可达）。
    #   判据 = **往返恒等 freq(length(f))≡f 与 length(freq(L))≡L（22 组，rel<1e-12）**
    #   + 量纲锚 ε=1 ⇒ L(1GHz)=74950 µm（解析值，与单位无关）+ 跨模块同口径
    #   （cpw_quasi_static 反提 n_eff²、既有 CPW 锚的 c/(4fn)）+ 旧写法必被证伪。
    #   **净增 0 锚**（能力层修正）。纯 stdlib · 实测 <0.1s。**15 判据**。**CI core 344→345**。
    "run_readout_mux_units_smoke.py",
    # v0.9.272（量子征程续行 A1）：**介电口径单一真源**（D-220 · caliber SSOT）——
    #   同符号 `eps_eff` 在量子侧曾有 4 个互不相同、互相零引用的取值（6.0/6.0/6.5/6.25），
    #   而几何反提真值 6.224562；6.0↔6.5 互差 **8.333%** ⇒ λ/4 腔长互差 240.080 µm（3.996%）
    #   ⇒ 频率峰峰 **199.8 MHz**（FDM 音间隔典型 10–50 MHz ⇒ 落到隔壁 4–20 个音）。
    #   🔴 **不统一成一个数**（fringe 场填充 ≠ 全截面填充，物理语义不同）⇒ 改为
    #   **建单一真源 + 显式声明偏离**：可反提的（TL）必须反提、不许写字面量；
    #   不可反提的（FRINGE）必须登记并给出「是什么/不是什么/偏离理由/敏感度」。
    #   🔴 **爆炸半径已实测**：ε 与几何解耦 ⇒ 只改报告值（腔长 +2.1886%），
    #   几何指纹 / DRC / LVS / 物理判决 / S4 串扰 **逐位不变**。
    #   **净增 0 锚**（既有 CPW 锚把 n_eff 当给定参数，本版只给它一个可反提来源）。
    #   纯 stdlib · 实测 **~2.0s**（19 判据；3 次阵列几何 + 5 点敏感度扫描，
    #   后者每次跑 solve_coupler）⇒ 120s 预算留 61× 余量。**CI core 345→346**。
    "run_substrate_caliber_smoke.py",
    # v0.9.273（量子征程续行 B1）：**超导薄膜动力学电感**（D-221）——
    #   补 `cpw_quasi_static` 自曝的「动力学电感未建模」。实测（T=20 mK, t=200 nm）：
    #   Al α=1.484% / Nb 1.187% / **NbTiN 7.790% / TiN 20.105%** ⇒ 含 L_kin 的 n_eff
    #   比纯几何高 **+0.739% / +0.592% / +3.822% / +9.592%**（高电感材料远超 FDM 音间隔容差）。
    #   🔴 **可锚性实测判死**：深低温双流体与 BCS 全积分给同一 L_k（工作点相对差 3.88e-08），
    #   物理上是 exp(−Δ/kBT) 量级（Al @20 mK ⇒ **1.08e-46**）⇒ 理论本身重合，
    #   不存在第二条独立数值路径 ⇒ **净增 0 锚**（给既有 CPW 锚加 α_kin = 参数化扩展）。
    #   🔴 **自己纠正一个猜测**：动力学电感**不能**解释 v0.9.269 观测到的 0.2037% 偏差
    #   —— 它把 n_eff **上推** 0.739%（2.494907 → 2.513353），反而过冲；设计常量 2.5
    #   既非纯几何值也非含电感值，落在两者之间且**无推导过程**（G5 机器化）。
    #   纯 stdlib · 实测 main 0.74s ⇒ 120s 预算 160× 余量。**21 判据**。**CI core 346→347**。
    "run_kinetic_inductance_smoke.py",
    # v0.9.274（量子征程续行 B2）：**有限导体厚度 / 表面阻抗**（D-222）——
    #   补 `cpw_quasi_static` 自曝的「不含导体厚度 / 不含表面阻抗」。D-221 只补了**电感侧**，
    #   损耗侧此前全仓 `skin_depth` **零命中**，`sc_readout.tan_delta_surface=1e-6` 是**手填参数**。
    #   🔴 **一个公式统摄四象限**：Z_s(t) = (jωμ0/k)·coth(k·t)，k=√(jωμ0σ)，σ=σ1−jσ2。
    #   四个解析极限全部逐位验证：厚膜 → (ρ/δ)(1+j) 残差 **0.000e+00**；
    #   薄膜 → Im/Re = (2/3)(t/δ)²（实测 6.666667e−05 vs 解析逐位同）；
    #   超导厚膜 → ωμ0λ（1.000000000000）；与 D-221 的 L_k 对拍残差 **≤2.0e−16**。
    #   🔴 **零厚度无定义**（CPW 边缘电流奇点使损耗积分对数发散）⇒ t=0 一律 raise，
    #   不做"给个默认厚度"的静默兜底。**薄膜区用半无限 ρ/δ 会低估 R_s 达 43.59×**
    #   （NbTiN）/ 35.59×（TiN）⇒ t 是必需参数而非精度旋钮。
    #   🔴 **可锚性判死，且理由与 D-221 不同**：D-221 是"两条都对的路径重合"，
    #   D-222 是"**另一条路径物理失效**"（深低温两流体 R_s ∝(T/Tc)^4 vs BCS ∝exp(−Δ/kT)，
    #   20 mK 差 **1.563e+38 倍**）—— 后者更危险，看起来像"有分歧"易被误当可锚。
    #   **净增 0 锚**。纯 stdlib · 实测 main 0.69s ⇒ 120s 预算 173× 余量。**27 判据**。
    #   **CI core 347→348**。
    "run_conductor_surface_smoke.py",
    # v0.9.275（量子征程续行 A3）：**公开函数可达性**（D-223）——
    #   补「死函数 ⇒ 无门禁覆盖 ⇒ 自由腐烂」。v0.9.271 修的那个 1e6 倍单位错
    #   （`sc_readout_mux.resonator_freq_ghz`）能潜伏，根因不是缺门禁，而是
    #   **该函数全仓零引用** ⇒ 没有判据能碰它。已有 `dead_assert_guard` 只扫
    #   `scripts/*_probe.py` 的突变锚点是否还在活代码里，**与本门禁不重叠**。
    #   🔴 **四层口径**（每层都是被假阳性逼出来的）：L1 跨模块符号 · L1b 本模块
    #   函数体外引用（路由表）· L2 字符串 + **`golden_fn` 函数对象**（531/541 条锚
    #   的黄金实现是 callable，不是字符串）· L3 同模块传递闭包（`_batch_*` 里的
    #   `*_golden` 被同文件包装调用）。修完三层，假阳性 533 → 297 → **95**（占 3399 的 2.80%）。
    #   🔴 **双向判据**：新增零引用函数 ⇒ 红；**修好了但没删登记 ⇒ 也红**
    #   （防「登记了就不管」，这是登记制最常见的腐烂方式）。用**精确集合**而非
    #   通配正则 —— 正则会把新增的死函数一起吞掉，判据失去判别力。
    #   🔴 **反向锁定 17 个关键函数**（含 v0.9.271 的 bug 函数），一旦变回死函数
    #   就意味着「接线被拆了」⇒ 立即红。**净增 0 锚**。
    #   纯 stdlib（ast/os/sys）· 实测 main 4.28s ⇒ 120s 预算 28× 余量。**16 判据**。
    #   **CI core 348→349**。
    "run_reachability_smoke.py",
    # 🔴 v0.9.277（量子闭环 M2 · D-225）：**deck 导入链** —— 把 D-215 的契约层接到
    #   文件/env 导入（路径 / dict / `LDA_QUANTUM_DECK` → 已校验 deck + loader 元信息）。
    #   🔴 **不塞进 `quantum_deck.py`**：该模块被本门禁 F3 断言**零文件 IO**（源码无
    #   `open(`）⇒ 契约层不认识"文件"。**loader 段只回带不进判决**（G7 机器核、
    #   文件加载 vs 程序内构造同限值 ⇒ verdict+violations 逐字相同）。
    #   **sha256 记账不写 `loaded_at`**（时间戳会让 determinism 门禁红）。
    #   **env 独立 `LDA_QUANTUM_DECK`**（光子 `LDA_FOUNDRY_DECK`，键集 10 vs 3 不可混）。
    #   **净增 0 锚** · 纯 stdlib · 实测 0.32s。**15 → 24 判据**（本版只扩判据，
    #   门禁本身 v0.9.268 已在册，不重复登记）。
    #
    # 🔴 v0.9.278（量子闭环 M3 · D-226）：**编译后噪声感知资源核算** —— 在 ft_compiler 的
    #   物理 op 序列上叠加门级错误率预算，出四条核算：累积上界 / **可证双侧界**
    #   （`p_max ≤ p_exact ≤ Σp`，Weierstrass 不等式的直接推论）/ 并行化整数比 /
    #   纠错轮数（**定义式复算** `1−(1−p_L)^{r−1} < p_c ≤ 1−(1−p_L)^r`）。
    #   🔴 **不是仿真器**（R3 断言 `not_a_simulator`）—— 只补 `schip_case.G-D` 的
    #   "资源核算"半边，"线路级仿真"那半边**仍然缺**。**净增 0 锚**（累积上界是定义式、
    #   轮数是整数恒等、gain 是精确有理 ⇒ 三类都撞已判死理由）。
    #   纯 stdlib · 实测 0.30s。**19 判据**。
    "run_noise_aware_schedule_smoke.py",
]

# ═══════════════════════════════════════════════════════════════════════════
# `--tag core-fast`：**日常反馈档**（v0.9.360）
# ═══════════════════════════════════════════════════════════════════════════
#: 排除阈值（秒）。实测耗时 ≥ 此值的门禁不进 fast 档。
#:
#: 🔴 **判据是「读实测台账」，不是手写名单**（`timeout_budget_baseline.json` 的
#: `elapsed_max_s`）。理由是本仓最贵的一条教训：手写名单与实测必然漂移
#: （`dnode.tracks_for` 重算一次、`run_drc` 再造一套检查器 —— 都是「两份真源」）。
#: 用台账的副作用是好的一面：某道门禁变慢会自动被排除，变快会自动回来。
FAST_EXCLUDE_SECONDS = 30.0


def heavy_smokes(threshold_s: float = FAST_EXCLUDE_SECONDS) -> set:
    """实测耗时 ≥ `threshold_s` 的 core 门禁集合（从超时预算台账读，不硬编码）。"""
    import json as _json
    path = os.path.join(_HERE, "timeout_budget_baseline.json")
    try:
        with open(path, encoding="utf-8") as fh:
            data = _json.load(fh)
    except (OSError, ValueError):
        return set()
    rows = data.get("rows", []) if isinstance(data, dict) else []
    return {r.get("script", "") for r in rows
            if float(r.get("elapsed_max_s", 0.0) or 0.0) >= threshold_s}


def core_fast_smokes(threshold_s: float = FAST_EXCLUDE_SECONDS) -> List[str]:
    """`core` 减去实测重门禁 —— 日常迭代用这一档，**发布前必须跑完整 core**。"""
    heavy = heavy_smokes(threshold_s)
    return [s for s in CORE_SMOKES if s not in heavy]


#: 预计算（供门禁与 CLI 共用；`heavy` 由台账决定 ⇒ 台账更新后随之变化）
CORE_FAST: List[str] = core_fast_smokes()

# 🔴🔴 非 core 豁免登记表（v0.9.41 补建）——**没登记 = 门禁缺口**。
#
# 血案（v0.9.41 全量 core 回归后审计发现）：`run_production_smoke.py` 自 M3
# （v0.9.39）建成起就**从未进过任何回归集**，而设计文档、production_plan 注释
# 与项目 memory 三处都写着「进 CI 防回归」⇒ 生产链路四赛道 17 任务长期裸奔，
# 坏了不响。典型「标签≠行为」：文档说有门禁 ≠ 门禁真在跑。
#
# 根因：`_discover_all()` 只负责发现，没有任何机制要求「新 smoke 必须进 core
# 或显式声明不进」。于是扩库时漏接线成为静默默认。
#
# 本表是**唯一合法的不进 core 通道**，且必须附实测理由。准入准则见文件头：
# core = 纯 numpy 快速（ubuntu CI 可跑）。凡实测 <5s 且无 torch/numba/cupy/
# meep/tidy3d 依赖者，**无权豁免**，必须进 core。
#
# 判据由 `run_ci_coverage_gate_smoke.py` 强制（且该 smoke 自身在 core 集内，
# 自食其规则）：lda/ 下每个 run_*_smoke.py 必须 ∈ CORE_SMOKES 或本表，且本表
# 每项理由非空 ⇒ 否则 FAIL。新增 smoke 不接线 = 立刻红。
#
# 实测基准：managed python 3.13，**2026-09-06 N-2 全量复测**（18/18 逐条重跑，
# rc 全 0；复测脚本 probe_noncore*.py，结果在 .cache/noncore_measured.json 与当日日志）。
# 🔴 复测发现两条旧理由失真已修正：sparams_3d 旧称「>60s 超时」实为 47.2s 完成；
#    sparams_loop 旧称「>60s 超时」实为 64.3s 完成（numba 运行时确被依赖链间接载入）。
#
# 🔴🔴 v0.9.144（D-147）：上段那次 N-2 复测之后，**18 项有 23 天没被任何自动化执行过**
# —— 「进了豁免表」被默认当成「没事了」，正是 v0.9.41 血案的弱化版（豁免表 ≠ 执行）。
# 现补**受跟踪复测台账** `lda/noncore_replay_ledger.json`（由 `scripts/noncore_replay.py`
# 写入；`last_green` 只在复测为绿时前移 ⇒ 红了就停旧日期，时效判据自然变红），
# 并由 `run_noncore_reason_smoke.py` 的 ⑪~⑱ 判据守护（覆盖 / 形状 / 时限 90 天 /
# 与理由数字一致 ±20% / 默认 300s 预算余量 ≥1.5× + 四道反向）。
# 🔴 维护动作：跑 `python scripts/noncore_replay.py`（串行 + 项间冷却，防 Kernel-Power 41
#    掉电）复测并刷新台账；只读体检 `python scripts/noncore_replay.py --check`（秒级）。
NON_CORE_SMOKES: Dict[str, str] = {
    # ---- 重仿真（实测 ≥25s，远超 CI 快速集预算）----
    "run_design_outcome_smoke.py": "重仿真：设计闭环全链路，实测 58.2s",
    "run_adjoint_loop_smoke.py": "重仿真：伴随优化迭代循环，实测 55.1s",
    "run_coupler_design_smoke.py": "重仿真：耦合器参数扫描反解，实测 53.0s",
    "run_adjoint_design_smoke.py": "重仿真：伴随法设计，实测 40.0s",
    "run_shape_design_smoke.py": "重仿真：形状优化迭代，实测 31.6s",
    "run_spectral_design_smoke.py": "重仿真：谱响应设计扫描，实测 26.8s",
    "run_adjoint3d_smoke.py": "3D 伴随仿真（重），实测 22.6s",
    "run_sparams_smoke.py": "FDTD 分束仿真（重），实测 25.1s",
    # ---- 中量（5~25s，超出 core 快速预算但非极限）----
    "run_ir_smoke.py": "IR 全量求解回归，实测 21.3s",
    "run_inverse_design_smoke.py": "逆向设计迭代，实测 19.4s",
    "run_hybrid_design_smoke.py": "混合参数化设计扫描，实测 17.2s",
    "run_port_acceptance_smoke.py": "端口验收 3D 判据，实测 10.4s",
    "run_phc_anchor_smoke.py": "光子晶体本征解（ARPACK 迭代），实测 8.4s",
    # ---- 超长（复测均能跑完、非卡死；numba 由依赖链运行时间接载入，仓库无显式 import）----
    "run_sparams_3d_smoke.py": "3D 端口 S 参数仿真（重），实测 59.2s 完成（N-2 复测修正旧注误记的截断描述）",
    "run_sparams_loop_smoke.py": "3D 闭环 + numba JIT（依赖链间接载入，首次编译慢），实测 64.3s 完成（N-2 复测修正旧注误记的截断描述）",
    # ---- 极重设计闭环（判明为「慢」而非「缺陷」后才准豁免；理由须含真实耗时，不得写「超时」了事）----
    "run_wdm_splitter_smoke.py": "重设计闭环：WDM×分束树联合，实测 163.3s 完成（非卡死）",
    "run_design_package_smoke.py": "重设计闭环：4 类设计包 schema 全链路，实测 120.4s 完成（非卡死）",
    "run_hybrid_multi_smoke.py": "重设计闭环：多波长加权联合，实测 69.7s 完成（非卡死）",
}

# D-63 收紧：旧判定只看「输出里是否含未安装/无 GPU 等字样」→ 副作用是把真失败
# 误记成 SKIP（例如断言失败但正文里恰好提到「gdsfactory 未安装」的 PASS 行）。
# 新判定两级：
#   ① 显式 SKIP 行（行首 SKIP / [SKIP] / SKIPPED）→ 无条件记 SKIP；
#   ② 环境缺失短语 → 仅当输出中**没有**真失败痕迹（Traceback / AssertionError /
#      FAIL 行）时才记 SKIP，否则一律 FAIL（宁可红，不可假绿）。
_SKIP_LINE_RE = re.compile(r"^\s*\[?\s*(SKIP|SKIPPED)\b", re.I)
_SKIP_ENV_MARKERS = ("无 GPU", "无gpu", "no GPU", "no gpu", "GPU 不可用",
                     "torch 未安装", "numba 未安装", "not installed",
                     "未安装", "环境缺失")
_FAIL_EVIDENCE_RE = re.compile(
    r"(Traceback \(most recent call last\)|AssertionError|^\s*(FAIL|ERROR)\b)",
    re.M)


def _discover_all() -> List[str]:
    """自动发现 lda/ 下全部 run_*smoke*.py + run_harness.py（去重、排序）。"""
    files = set()
    for fn in sorted(os.listdir(_HERE)):
        if fn.startswith("run_") and fn.endswith("_smoke.py"):
            files.add(fn)
    if os.path.exists(os.path.join(_HERE, "run_harness.py")):
        files.add("run_harness.py")
    return sorted(files)


# 🔴 失败状态全集：任何新增状态（如 CRASH）**必须**登记于此，否则
# `n_fail` 统计不到 ⇒ 红灯变绿 ⇒ 静默假绿。这是「宁红不假绿」的记账底线。
_FAIL_STATUSES = ("FAIL", "ERROR", "TIMEOUT", "CRASH")

# 🔴 v0.9.144（D-147）：非 core 项的 per-item 超时预算（与 `_BUILTIN_TIMEOUT_OVERRIDE` 分开）。
#
# 为什么单立一张表，而不是塞进 `_BUILTIN_TIMEOUT_OVERRIDE`：
#   `scripts/ci_core_batched._write_baseline` **只为 `_BUILTIN_TIMEOUT_OVERRIDE` 的成员建行**
#   ⇒ 塞进去会把「**基线行数 == CI core 数**」的 1:1 语义解耦（B5/B6 强制 1:1 ⇒ 还得同步
#   刷成 244 行），只为给 `--tag all` 修两条预算 —— 不划算。故单立此表：
#   解析链 `overrides.get(s, _BUILTIN.get(s, NON_CORE.get(s, timeout)))` 对 **core 项零影响**
#   （CORE 与 NON_CORE 两表互斥，且 core 项在上一级即命中）。
#
# 准入：**非 core 项在全局兜底 `--timeout 300s` 下余量 < 3×** 者必须在此配足。
#   实测（2026-09-29 D-147 复测 · 2 轮 @10T · 台账 `lda/noncore_replay_ledger.json`）：
#     · run_wdm_splitter_smoke   实测上界 163.86s ⇒ 300/163.86 = **1.83×**（< 2× 硬闸！）
#     · run_design_package_smoke 实测上界 129.25s ⇒ 300/129.25 = **2.32×**（< 3× 目标）
#   其余 16 项 ≥ 4.23×（最紧 run_sparams_loop 70.85s）⇒ 走全局 300s 即可，不登记。
#   档位沿用仓库既有先例（900/600/450 档）：600 = 163.86×3.66，450 = 129.25×3.48。
# 判据：`run_noncore_reason_smoke` ⑰（逐项 生效预算/实测上界 ≥ 3×）+ ⑱ 反向。
NON_CORE_DEFAULT_BUDGET_S = 300.0        # = run_ci_regression() 的默认 timeout（全局兜底）
NON_CORE_TIMEOUT_OVERRIDE: Dict[str, float] = {
    "run_wdm_splitter_smoke.py": 600.0,
    "run_design_package_smoke.py": 450.0,
}

# 内置 per-script 超时覆盖（秒）：实测耗时 + 安全边际，防慢机器上偶发 TIMEOUT
# 被误判为 FAIL（TIMEOUT 与真 FAIL 必须区分开）。调用方可通过 timeout_override 再覆盖。
#
# 🔴🔴 标定纪律（v0.9.112 立规 · 本表已因违反它**复发两次**）：
#   本项耗时**随锚数/规模增长**（扩基后普查面变大），预算若不同步上调 ⇒ 余量被
#   吃掉 ⇒ 周期性**假红 TIMEOUT**（rc=0 功能全绿，仅耗时超预算）。历史两次：
#     ① v0.9.111：falsifiability 600s（配给 ~159s 时代）与 fuzz（无覆盖走 300s）
#        双双假红 ⇒ 提到 1800 / 2000 —— **但只修了当时踩到的那两项，未做全表审计**。
#     ② v0.9.112：全量回归再次假红（`run_d_criterion_smoke` 余量 1.03×），全表
#        审计 14 项后发现 **5 项余量不足**（含 ① 刚配的 1800/2000，余量仅
#        1.61×/1.46×）⇒ 全表重标定到 **≥3× 余量**。
#     ③ v0.9.116：**同一项（`run_fdtd2d_mmi_smoke`）第三次踩线**（2.99→3.12→3.03
#        →2.97→**2.87×**，每轮刚补齐又被下一轮抖动吃回去）。复查证明本项
#        **参数固定、不 import 账本** ⇒ 纯抖动型（非规模增长），但抖动带实测可达
#        **±20%**（本轮 156.79s vs 前四轮 128–135s）。⇒ 暴露 ① ② 的**规则本身不
#        严谨**：以**单轮实测值**定 3× 不抗抖动 —— 该轮恰为谷值时配出的预算，
#        下轮抖动到峰值即破线。
#   新规（v0.9.116 细化）：**预算 ≥ 3 × 该项「跨轮实测上界」**（取历次全量回归的
#   `budget_audit.elapsed` 最大值，而非最近一次；无历史则取本轮实测 × 抖动裕度）。
#   纯抖动型项（不随规模增长）直接对齐同族档位一次给足，避免年年补。
#   每次扩基/发版后仍须看 `scripts/ci_core_batched.py` 跑完自动打印的「预算余量
#   体检」（写入报告 `budget_audit`；**<2× 列名告警**），**<3× 即须处置**。
#   **这是耗时余量，不含任何判据放宽**；且放宽上限属**单调放宽**（放宽上限不可能
#   使已 PASS 项变 FAIL）⇒ 同轮全量的通过性结论仍有效，**不必重跑**。
_BUILTIN_TIMEOUT_OVERRIDE = {
    # 内部含子回归 + greens 基准。
    # 🔴 v0.9.24：600 → **900s**（1.5× 余量防慢机器抖动）。历史：v0.9.23 把
    # `run_semivec_mode_smoke.py`（~97s）加入 CORE_SMOKES 时，industrial 当时
    # 内部嵌套重跑全量 core 子集，导致子回归 570s → 667.62s 撑破 600s ⇒ TIMEOUT。
    # 该嵌套重跑已于 v0.9.28 废弃（industrial 改为跑小的固定代表子集，~90s 且
    # 负载无关），900s 余量纯属保守，不含任何判据放宽。
    # 🔴 v0.9.119（T6.2 复评 · 血案 2 连带项）：子集成员 `run_d_criterion_smoke`
    #   （含 448 道基线残差普查 · **~174s 且随候选数线性增长**）已换出为
    #   `run_verify_waveguide_2d_smoke`（~7.7s 真数值验证）⇒ 恢复「小而快、负载无关」
    #   设计意图，并消除「继承 d_criterion 预算」的连带 FAIL 通道。900s **不动**
    #   （只放宽不收紧：换员后实测下降，900s 属保守留白）。
    # ⚠️ 这不是「放宽判据掩盖失败」：TIMEOUT 与 FAIL 是两种状态（见 _run_one），
    # 本项实测单独跑 **3/3 ALL PASS**，是纯耗时问题，不含任何物理/数值判据。
    "run_ci_industrial_smoke.py": 900.0,
    # 含 FDTD 分束仿真，实测 ~198s（v0.9.1 入 core）
    # 🔴 v0.9.112：实测升至 193.3 / 196.2s ⇒ 400s 仅 **2.04×** 余量，按「超时预算
    #   须随规模同步上调」纪律提到 **600s**（≈3.06×）。判据一字未改。
    # 🔴 v0.9.113（全量 CI core 180 后的「预算余量体检」）：`budget_audit` 报本项
    #   201.46s / 600s = **2.98×** —— 全表 14 项中**唯一 <3×** 者（`low_margin` 仍空，
    #   告警线 2× 未触）。系**负载抖动**（本项不在 F-07 迁移面内，无因果；同轮
    #   对照采集中同类重负载项抖动达 ±15%，如 e10_ring_fsr −13.6%）叠加规模自然
    #   增长 ⇒ 按「余量底线 ≥3×」提到 **660s**（≈3.28×）。**判据一字未改**，
    #   且属**单调放宽**（放宽上限不可能使已 PASS 项变 FAIL）⇒ 本轮全量结论仍有效。
    # 🔴 v0.9.132（P3 全量 CI core 200 条后的**基线刷新实测**）：本轮本项 **231.7s**
    #   ⇒ 660s 仅 **2.849×**，第三次跌回 <3×。归因三问：① 锚数未变（469），非规模增长；
    #   ② 本项不在本轮改动面内（改的是 fdtd2d_coupler / run_dc_transmission / 账本）；
    #   ③ **同轮对照反降**：同族 `run_splitter_readout_cal_smoke` 193.33→173.9s（−10%）
    #   ⇒ 判为**本项负载抖动**叠加跨轮上界自然抬升，**不是**系统性变慢。
    #   ⇒ 按「余量底线 ≥3×」并**对齐同档先例**（`run_ecosystem_smoke` 228.74→900 =
    #   3.935×、`run_harness` 216.91→900 = 4.149×）取 **900s（3.884×）**，一次性吸收
    #   ±30% 抖动，免再踩线（本项踩线史：v0.9.112 **2.04×** / v0.9.113 **2.98×** /
    #   v0.9.132 **2.849×** —— 三次都是「贴线」，故按先例一次给足而非逐次 +60s）。
    #   **判据一字未改**、属**单调放宽** ⇒ 本轮全量 200 条结论仍有效、不重跑。
    "run_splitter_readout_smoke.py": 900.0,
    # 含 FDTD 标定仿真，实测 ~179s（v0.9.1 入 core）
    # 🔴 v0.9.112：实测 173.4 / 168.6s ⇒ 400s 仅 **2.31×**，同纪律提到 **600s**（≈3.46×）。
    "run_splitter_readout_cal_smoke.py": 600.0,
    # 5 次 2D 半矢量本征解（ARPACK shift-invert）实测 ~89s（v0.9.23 入 core）
    "run_semivec_mode_smoke.py": 400.0,
    # v0.9.135（G12-H）：全矢量本征模求解器 smoke，实测 **106s**
    #   （3 次 SiN n_g 三点差分 L=2.4 ≈ 33s + 2 次网格收敛 h=0.005 ≈ 6s
    #    + 2 次 n_core±5% 反向扰动 ≈ 11s + 若干 L=1.2/1.5 本征解）。
    #   🔴 106s 对默认 300s 仅 **2.83×** < 3× 余量目标 ⇒ 按「余量底线 ≥3×」
    #   并**对齐同族先例**（上行 `run_semivec_mode_smoke.py` 400s）取 **400s
    #   （3.77×）**。判据一字未改，纯属预算登记。
    # 🔴 v0.9.137（G12-A + G12-B：只扩既有 smoke 的判据数，不新增 CI 成员）：
    #   判据 13→24 / 自检 9→23 行 ⇒ 跨轮实测上界 **108.4s → 150.1s（+38.5%）**，
    #   400s 余量跌到 **2.664×** < 3× ⇒ 被 `run_timeout_budget_ratchet_smoke` 的
    #   B9 目标棘轮当场判红。**归因**：本项**在改动面内**（G12-B 新增 4 自检 +
    #   4 门禁判据，含多次 3D `eigsh` 求解）⇒ **真增长，非抖动**。按
    #   「预算/3 ≥ 跨轮上界 × 1.25」= 150.1 × 1.25 × 3 = **562.9s** ⇒ 对齐同族
    #   **600s 档**（`splitter_readout_cal` / `device_library` / `fdtd2d_mmi`）取
    #   **600s（4.00×）**。**判据一字未改**，属**单调放宽**（放宽上限不可能使已
    #   PASS 项变 FAIL）⇒ 本轮全量 203 PASS 结论仍有效，不重跑。
    "run_full_vector_mode_smoke.py": 600.0,
    # v0.9.57：2D TEz FDTD 全场时域（主跑 dl=0.05 t_max=1200 + 判据 D 两次
    # dl=0.06 t_max=900），实测 ~95s ⇒ 配 400s（4× 余量，防慢机器抖动）。
    # 🔴 v0.9.115（全量 CI core 180 后的「预算余量体检」）：`budget_audit` 报本项
    #   134.82s / 400s = **2.97×** —— 与 `run_d_criterion_smoke` 并列全表最低
    #   （`low_margin` 仍空，告警线 2× 未触）。本项**不在本轮改动面内**（v0.9.115 只改
    #   名誉榜台账护栏 + 文档，零因果）⇒ 系**负载抖动**（v0.9.113 132.08s → 本版
    #   134.82s，+2.1%，落在同类重负载项 ±15% 抖动带内），叠加原注释「~95s」早已
    #   过期（那是早期数据）。按「余量底线 ≥3×」提到 **450s**（≈3.34×）。
    #   **判据一字未改**，且属**单调放宽**（放宽上限不可能使已 PASS 项变 FAIL）
    #   ⇒ 本轮全量结论仍有效，不必重跑。
    # 🔴 v0.9.116（全量 CI core 181 后的「预算余量体检」）：`budget_audit` 报本项
    #   **156.79s / 450s = 2.87×** —— 全表 14 项中**唯一 <3×** 者（`low_margin` 仍空，
    #   告警线 2× 未触）。**先归因**：① 本项**不 import 账本/候选表**、无任何
    #   `BENCHMARK_ORDER`/`len(...)` 循环 ⇒ 参数固定（`dl=0.05 t_max=1200` 主跑 +
    #   `dl=0.06 t_max=900` 判据 D 两次），**与锚数无关**；② 本项不在 v0.9.116 改动面内
    #   （零因果）；③ 同轮对照 `run_d_criterion_smoke` 173.51s **低于**上轮 202.79s
    #   （−14%）⇒ 机器状态**逐项波动**而非整机变慢。⇒ 系**纯负载/热抖动**
    #   （前四轮 128–135s → 本轮 156.79s，**+16~22%**，越出既有 ±15% 记录带）。
    #   按新规「3 × 跨轮实测上界」（156.79 × 3 = 470.4s > 450s）⇒ **违规，须上调**；
    #   因属纯抖动型，一次给足：提到 **600s**（≈3.83×，对齐同族档位
    #   `run_splitter_readout_cal_smoke` / `run_device_library_smoke`），可吸收
    #   **±27%** 抖动（≤600/3=200s 仍守 3×）。**判据一字未改**、**零锚改动**，
    #   属**单调放宽** ⇒ 本轮全量 181 PASS 结论仍有效，**不重跑**。
    "run_fdtd2d_mmi_smoke.py": 600.0,
    # 纯 4×4 Liouvillian RK4，实测 <3s；放宽只为慢机器上的解释器启动开销
    "run_lindblad_gate_smoke.py": 180.0,
    # EME 逐片本征解：9 条自校锚（含 dz/模式数/窗口三次收敛扫描），实测 ~33s
    "run_eme_taper_smoke.py": 400.0,
    # 🔴 v0.9.112（2026-09-19 全量回归实测）重标定 180 → **600s**。
    #   旧 180s 对应下方原注释「~15s」——那是**独立候选还很少时**的数据；本项 ③ 是
    #   **全部已接线严格独立候选的基线残差普查**（当前 **448 道**），耗时随候选数
    #   线性增长 ⇒ 10 线程实测 **173.95s**（standalone）/ **175.52s**（全量内），
    #   旧预算余量仅 **1.03×**（≈6s）。v0.9.112 二轮全量即被负载抖动拖成
    #   **TIMEOUT 假红**，并**连带** `run_ci_industrial_smoke` FAIL（其契约代表子集
    #   含本项，见该文件 `_SUBSET_CONTRACT`）。独立复跑 rc=0：**10 PASS / 0 FAIL**
    #   （③ 448/448 全部登记、基线残差全 >1e-12）。配 600s（≈3.4× 余量）。
    #   **判据一字未改**——这不是放宽判据，TIMEOUT 与 FAIL 是两种状态。
    # 🔴 v0.9.115（全量 CI core 180 后的「预算余量体检」）：实测 **202.79s** ⇒ 600s
    #   仅 **2.96×**，本项与 `run_fdtd2d_mmi_smoke` 并列全表最低（`low_margin` 仍空）。
    #   本项**不在本轮改动面内**（零因果）⇒ 系**负载抖动 + 规模自然增长**：v0.9.112
    #   实测 173.95 / 175.52s → 本版 202.79s（**+16%**，略越 ±15% 抖动带）；成因是
    #   本项 ③ 为**全部已接线严格独立候选的基线残差普查**（当前 448 道），耗时随
    #   候选数**线性增长**，属**结构性**。按「余量底线 ≥3×」提到 **660s**（≈3.25×，
    #   与 `run_splitter_readout_smoke` 同档）。**判据一字未改**，属**单调放宽**
    #   ⇒ 本轮全量结论仍有效，不必重跑。
    # 🔴 v0.9.210（全量 CI core 295 后的「预算余量体检」）：并入本轮样本后上界抬到
    #   **233.34s** ⇒ 660s 仅 **2.828×**，跌破 ≥3× 目标档、且是全表唯一 <3× 项
    #   （`low_margin` 仍空，2× 硬闸未触）⇒ B9 目标棘轮红（`ratchet_below_target`
    #   被 `min(prev=0, …)` 语义钉在 0，正是 v0.9.132 立的那道锁**按设计**红了）。
    #   **归因三问**：① 本项 ③ 为**全部已接线严格独立候选的基线残差普查**，耗时随
    #   候选数**线性增长**，属**结构性**——v0.9.115 记的 448 道 → 本轮 **468 道**
    #   （+4.5%）且账本 486→490；② 本项**不在 v0.9.208~210 改动面内**（零因果，
    #   PS-M1/G4 传感窗口 + B469~B472 锚均不触碰判据 D 普查面）；③ 同轮对照**整轮
    #   存在 ~+20s 常量开销**（小项 `run_l1_spec_smoke` 1.58→20.4s、`run_mcp_smoke`
    #   4.19→22.5s 等十余项同幅抬升）⇒ 属**整轮口径/负载**现象，非本项单独劣化。
    #   ⇒ 两层成因叠加（结构性增长 + 整轮常量开销），按先例「**一次给足**」并吸收
    #   ±25~30% 抖动：`budget ≥ 233.34 × 1.25 × 3 = 875.0s` ⇒ 取 **900s（3.857×）**，
    #   对齐仓库既有 900s 档先例（`run_ecosystem_smoke` 3.935× / `run_harness`
    #   4.149× / `run_ci_industrial_smoke`）。**判据一字未改**，属**单调放宽**
    #   ⇒ 本轮 294 项 PASS 结论仍有效，不必重跑。
    #   ⚠️ **不得**改用「抬高 `ratchet_below_target`」来消 B9 红——那正是 v0.9.132
    #   修掉的「刷新即放宽」失效形态。
    "run_d_criterion_smoke.py": 900.0,
    "run_b28_nullfit_smoke.py": 120.0,
    # v0.9.75：报告确定性护栏，纯标准库单元级，实测 <2s
    "run_report_determinism_smoke.py": 120.0,
    # T-8（v0.9.38）：live 从「无 GPU 即 SKIP（秒级）」变为「CPU 真跑」——
    # DC 全波段 7 波长 123.1s + YB 163.8s ≈ 287s，正好压原默认 300s 线 ⇒ 配
    # 600s（≈2× 余量）。这不是放宽判据：判据一个字未改，只是给慢机器留耗时余量。
    # 2026-09-05 再调：本项曾**两次在 20 线程满载下触发整机硬掉电**
    # （Kernel-Power 41 / BugcheckCode=0 + Kernel-Processor-Power 37 固件限速；
    # 内存 63GB 充足已排除 OOM）⇒ 由 lda_solver/threads.py 把并发压到一半核心
    # （上限 10）降功耗峰值。代价是耗时上升，故预算提到 1200s。
    "run_coupler_band_smoke.py": 1200.0,
    # T-8：5 器件 live 全跑（DC 15.3s / YB 19.1s / WG numba 秒级 / Bragg 19.9s
    # / Ring <0.1s），干净实测 ~60-80s；配 600s 只为 numba 首次 JIT 编译（冷
    # 缓存 ~30s）与慢机器抖动留余量。
    # 🔴 v0.9.183：2026-10-02 全量回扫实测上界 **451.0s** ⇒ 600s 仅 1.33×（<2× 硬闸）
    #   ⇒ 提到 **1500s**（≈3.3×）。判据一字未改，纯耗时余量。
    "run_device_library_smoke.py": 1500.0,
    # 反自证桩护栏：路径① 8 类断言 + 全锚重计算（正向/反向/灵敏度/无回归/对外账本/
    # 路径② 复现/JSON 序列化/行为判据自检）。判据一字未改，纯耗时余量。
    # 🔴 v0.9.111（2026-09-19 全面审计 F-19）：实测耗时已随锚数增长远超旧预算 ——
    #   B-25~B-28 四轮扩基（+52 锚）后本项 10 线程实跑 **1098.6s**，而旧预算 600s
    #   （下方原注释所记 ~159s 是扩基前数据）⇒ 全量 CI 必然 TIMEOUT 并计为 FAIL
    #   （**假红**：rc=0 功能全绿，只是耗时超预算）。独立复跑确认 rc=0：
    #   13/13 PASS · 严格独立 448 · 全量 469 锚零回归。
    # 🔴 v0.9.112（全表超时预算审计）：v0.9.111 配的 1800s 余量仅 **1.61×**
    #   （实测 1105.0 / 1118.7s）—— 与本表 `run_d_criterion_smoke` 同属
    #   「预算未随规模同步」的**欠标定**，重机器/热降频下**同样会假红** ⇒
    #   提到 **3600s**（≈3.2×）。判据一字未改。
    # 🔴 v0.9.183：2026-10-02 全量回扫实测上界 **1262.1s** ⇒ 3600s 仅 2.85×
    #   （低于 3× 目标档）⇒ 提到 **4200s**（≈3.3×）。判据一字未改。
    "run_benchmark_falsifiability_smoke.py": 5400.0,  # v0.9.420 实测上界 1559.17s ⇒ 3.46×
    # 🔴 v0.9.111（2026-09-19 全面审计 F-19 · 本项此前**无覆盖**，走默认 300s）：
    #   红队锚面 fuzz —— 对全部 52 锚逐锚做规则式参数扰动并用 run_verification 判卷。
    #   攻击面大 ⇒ 10 线程实跑 **1315.8s** rc=0（"红队锚面 fuzz smoke: PASS"）；
    #   旧默认 300s 下必然 TIMEOUT 被误判 FAIL。
    # 🔴 v0.9.112（全表超时预算审计）：2000s 余量仅 **1.46×**（实测 1337.7 / 1367.6s）
    #   ⇒ 提到 **4200s**（≈3.1×）。判据一字未改。
    # 🔴 v0.9.137（全量 CI core 204 后 B9 目标棘轮判红 · **既有遗留、非本轮引入**）：
    #   跨轮上界 **1402.1s** / 4200s = **2.995×** —— 差 0.17% 未达 3× 目标档
    #   （该 2.995× 已存在于 v0.9.135 写下的基线里，而 `ratchet_below_target` 当时
    #    被 `min(prev=0, …)` 语义钉在 **0** ⇒ 上个版本的刷新埋下了这颗雷，本轮才响）。
    #   **归因三问**：① 本项对**全部锚**逐锚扰动 ⇒ 耗时**随锚数增长**，但本轮锚数
    #   469 未变、上界 1402.1 与上版基线同源 ⇒ 非本轮增长；② 本项**不在 v0.9.137
    #   改动面内** ⇒ 零因果；③ 同轮对照 `run_d_criterion_smoke` 202.8s 与上版持平
    #   ⇒ 非整机变慢。⇒ 抖动/缓慢增长型，按先例「**一次给足**」并吸收 ±25~30% 抖动：
    #   `budget/3 ≥ 跨轮上界 × 1.25` = 1402.1 × 1.25 × 3 = **5257.9s** ⇒ 取
    #   **5400s（3.851×）**。**判据一字未改**，属**单调放宽** ⇒ 本轮全量结论仍有效，
    #   不重跑。⚠️ **不得**改用「抬高 `ratchet_below_target`」来消此红 —— 那正是
    #   棘轮要防的「静默放宽」，阈值只许人工下调。
    "run_redteam_anchor_fuzz_smoke.py": 5400.0,
    # =====================================================================
    # 🔴 v0.9.119（波次 6 · T6.5 前哨）：**「默认 300s 口径」的欠标定清偿**
    #
    # 发现路径（本轮全量 CI core 183 后的分析）：T6.1 建立的「超时预算棘轮」门禁
    #   （`lda/run_timeout_budget_ratchet_smoke.py` · 判据 B8 硬闸 ≥2× / B9 目标 <3×）
    #   **只覆盖本表**（当时 14 项）。而 `_run_one` 的取值是
    #   `overrides.get(s, _BUILTIN_TIMEOUT_OVERRIDE.get(s, timeout))` ——
    #   **其余 169 项一律走 `--timeout` 默认 300s**，**永不被门禁看见**。
    #   把 11 份历史全量报告（`_ci_core_179..183` + `_v111_*`）与 183 个 smoke 对齐，
    #   取**跨轮实测上界**（非最近一次）后，**恰有 4 项低于 3× 铁律、其中 3 项连 2× 硬闸都过不了**：
    #     · run_empirical_anchor_smoke   264.13s / 300s = **1.136×**  ← 低于硬闸
    #     · run_ecosystem_smoke          228.74s / 300s = **1.312×**  ← 低于硬闸
    #     · run_harness                  216.91s / 300s = **1.383×**  ← 低于硬闸
    #     · run_ir_inverse_design_smoke  113.73s / 300s = **2.638×**  ← 低于目标
    #   ⇒ **口径分裂**：门禁声明的硬闸在**未覆盖面**上从未生效；这 3 项只要抖动
    #   +15~30% 就直接 TIMEOUT 假红，而**门禁一声不响**（跑满 300s 才可能复现）。
    #   这正是 T6.1 立规要根治的同一类缺陷（「预算未随规模同步 ⇒ 余量吃光 ⇒
    #   周期性假红」），只是发生在**默认口径那 169 项**上。
    #
    # 处置（**只改上限、零判据改动、属单调放宽** ⇒ 已跑结论仍有效、不重跑）：
    #   逐项按「3 × 跨轮实测上界」给足，并对齐既有的「纯抖动型一次给足 ≈3.8~4.5×」
    #   档位（先例：v0.9.116 `run_fdtd2d_mmi_smoke` 600s ≈3.83×，可吸收 ±27% 抖动）。
    #   同时把 4 项**纳入本表** ⇒ 从此受 T6.1 门禁 B8/B9/B10 保护（覆盖 14→18）。
    #
    # 🔴 诚实边界（留作 T6.5）：本次只清偿**已实测到的 4 项**，**并未**把门禁覆盖面
    #   从 18 项扩到全 183 项 —— 那需要基线表带上「默认预算」语义 + `--write-baseline`
    #   为 183 项建行 + 配套反向突变证明（B18+）。当前残余风险 = 「未来某项耗时越过
    #   300s 时，门禁不会红」；缓解手段是本轮分析所用的跨轮上界脚本与
    #   `scripts/ci_core_batched.py` 跑完打印的 `budget_audit`（覆盖全 183 项）。
    # ---------------------------------------------------------------
    # 报告写入者 + 反自证桩护栏之一；本轮实测 233.46~264.13s（n=11，跨轮上界 264.13s）。
    # 3 × 264.13 = 792.4 ⇒ 取 1200s（**4.54×**，可达 400s 仍守 3×）。
    "run_empirical_anchor_smoke.py": 1450.0,  # v0.9.420 实测上界 420.16s ⇒ 3.45×
    # 生态闭环 smoke（含 d9x 报告链），跨轮 194.48~228.74s（n=11）。
    # 3 × 228.74 = 686.2 ⇒ 取 900s（**3.93×**，可达 300s 仍守 3×）。
    "run_ecosystem_smoke.py": 900.0,
    # 对拍隔离 · 纯静态扫描（97 个报告 + 202 个源码 + CORE 名单），实测 ~1.31s ⇒ 预算 120s 留 ~92×
    "run_xcheck_isolation_smoke.py": 120.0,
    # 验证 harness 主入口（本版 T6.3 的改动面：线程预算下沉到 harness 自身，
    #   仅多一次 `apply_thread_budget()` 调用与一行披露打印，量级 ~ms ⇒ 对
    #   216.91s 的跨轮上界无实质影响，但**仍按新规给足余量**）。
    #   跨轮 207.28~216.91s（n=11，抖动带极窄 ±2.3%）。3 × 216.91 = 650.7 ⇒ 取 900s
    #   （**4.15×**，可达 300s 仍守 3×）。
    #   🔴 v0.9.223：全量基线（n=48）上界升至 **304.78s**（QS-M6 加锚后账本 505 道，
    #   本 smoke 走全账本独立候选 ⇒ 结构性变慢，非负载抖动）⇒ 原 900s 仅 **2.953×**
    #   （**B9 目标棘轮红**，按设计顶回）。按「一次给足 ≈3.8~4.5×」抬到 **1400s**
    #   = **4.59×**（**只抬该项耗时上限 · 属单调放宽 · 绝不抬 ratchet_below_target**）。
    "run_harness.py": 1400.0,
    # 逆设计 IR smoke，跨轮实测 113.73s（n 较小）。3 × 113.73 = 341.2 ⇒ 取 450s
    #   （**3.96×**，可达 150s 仍守 3×）。
    "run_ir_inverse_design_smoke.py": 450.0,

    # T7-B4 新增：183-run 实测 0.1s · 3.05× 取整 · 不低于默认 300s
    "lda_harness/run_empirical_bank.py": 300.0,
    # T7-B4 新增：183-run 实测 0.6s · 3.05× 取整 · 不低于默认 300s
    "run_active_device_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.6s · 3.05× 取整 · 不低于默认 300s
    "run_adapter_shard_layout_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 1.8s · 3.05× 取整 · 不低于默认 300s
    "run_admin_token_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 34.1s · 3.05× 取整 · 不低于默认 300s
    "run_agent_loop_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.5s · 3.05× 取整 · 不低于默认 300s
    "run_agent_verify_link_contract_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.6s · 3.05× 取整 · 不低于默认 300s
    "run_api_v1_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.5s · 3.05× 取整 · 不低于默认 300s
    "run_astar_route_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.5s · 3.05× 取整 · 不低于默认 300s
    "run_b11_fsr_peakfit_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 2.1s · 3.05× 取整 · 不低于默认 300s
    "run_b28_modulator_vpi_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.5s · 3.05× 取整 · 不低于默认 300s
    "run_b29_thermal_phase_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.6s · 3.05× 取整 · 不低于默认 300s
    "run_b30_readout_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.1s · 3.05× 取整 · 不低于默认 300s
    "run_b31_soref_bennett_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.3s · 3.05× 取整 · 不低于默认 300s
    "run_b32_qcse_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.1s · 3.05× 取整 · 不低于默认 300s
    "run_b33_apd_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 1.1s · 3.05× 取整 · 不低于默认 300s
    "run_b5b7_rollback_floor_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 56.1s · 3.05× 取整 · 不低于默认 300s
    "run_benchmark_crosscheck_report.py": 300.0,
    # T7-B4 新增：183-run 实测 0.1s · 3.05× 取整 · 不低于默认 300s
    "run_bounty_ledger_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.1s · 3.05× 取整 · 不低于默认 300s
    "run_bragg_gds_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 8.8s · 3.05× 取整 · 不低于默认 300s
    "run_calibrate_kappa_grid_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.5s · 3.05× 取整 · 不低于默认 300s
    "run_chip_acceptance_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.5s · 3.05× 取整 · 不低于默认 300s
    "run_chip_design_demo.py": 300.0,
    # T7-B4 新增：183-run 实测 0.5s · 3.05× 取整 · 不低于默认 300s
    "run_chip_layout_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.2s · 3.05× 取整 · 不低于默认 300s
    "run_chip_scale_demo.py": 300.0,
    # T7-B4 新增：183-run 实测 0.1s · 3.05× 取整 · 不低于默认 300s
    "run_ci_coverage_gate_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.5s · 3.05× 取整 · 不低于默认 300s
    "run_ci_crash_classify_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 8.4s · 3.05× 取整 · 不低于默认 300s
    "run_cli_smoke.py": 300.0,
    # ⚠️ v0.9.129 决策（T1.2）：`run_cli_build_smoke.py` **故意不入本表** ——
    #   实测 **~20s**（含 BraggMirror 闭环 2D FDTD），远低于默认兜底 300s；本表语义
    #   是「实测耗时 + 安全边际，防慢机器上偶发 TIMEOUT」，20s 项配 300s 行只制造
    #   审计噪声（它仍受全局默认 300s 兜底）。理由与 T1.3/G4 同（见下方
    #   `run_lvs_geom_smoke.py` 处的完整决策：基线行须有**本轮全量实测**样本，
    #   B5 拦未登记项；单项手补行会把 `core_smokes_at_measurement` 一并刷新 ⇒ 半拉子账）。
    # ⚠️ v0.9.130 决策（T1.1）：`run_design_tapeout_smoke.py` 同样**故意不入本表** ——
    #   实测 <1s（纯装配 + GDS 导出，无引擎求解）；同 T1.2/T1.3 例（远低于默认兜底
    #   300s 的项配 300s 行只制造审计噪声）。
    #   ⇒ 按 T7-B4 之后入 core 的 10 条同例处理，**不要手填数字**。
    # ⚠️ v0.9.131 决策（P2）：`run_p2_usability_smoke.py` 同样**故意不入本表** ——
    #   实测 **4.2s**（跑 CLI --help ×5 + 生成器 --check + 文档静态扫描，无求解）；
    #   同 T1.1/T1.2/T1.3 例（远低于默认兜底 300s 的项配 300s 行只制造审计噪声）。
    # T7-B4 新增：183-run 实测 0.1s · 3.05× 取整 · 不低于默认 300s
    "run_compact_model_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.5s · 3.05× 取整 · 不低于默认 300s
    "run_corner_performance_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.5s · 3.05× 取整 · 不低于默认 300s
    "run_count_consistency_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.5s · 3.05× 取整 · 不低于默认 300s
    "run_coverage_deadzone_closure_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 30.1s · 3.05× 取整 · 不低于默认 300s
    "run_cpo_array_scale_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.2s · 3.05× 取整 · 不低于默认 300s
    "run_cpo_array_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 28.6s · 3.05× 取整 · 不低于默认 300s
    "run_crosscheck_flywheel_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.7s · 3.05× 取整 · 不低于默认 300s
    "run_cs_agent_chat_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.1s · 3.05× 取整 · 不低于默认 300s
    "run_d06_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.1s · 3.05× 取整 · 不低于默认 300s
    "run_d10_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.9s · 3.05× 取整 · 不低于默认 300s
    "run_data_layer_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 66.8s · 3.05× 取整 · 不低于默认 300s
    "run_dc_transmission_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 24.2s · 3.05× 取整 · 不低于默认 300s
    "run_device_fdtd_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.1s · 3.05× 取整 · 不低于默认 300s
    "run_drc_fix_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.4s · 3.05× 取整 · 不低于默认 300s
    "run_drc_pdk_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.4s · 3.05× 取整 · 不低于默认 300s
    "run_drc_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 81.5s · 3.05× 取整 · 不低于默认 300s
    "run_e10_ring_fsr_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.5s · 3.05× 取整 · 不低于默认 300s
    "run_ecosystem_publish_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.5s · 3.05× 取整 · 不低于默认 300s
    "run_ecosystem_review2_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.5s · 3.05× 取整 · 不低于默认 300s
    "run_ecosystem_review3_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.5s · 3.05× 取整 · 不低于默认 300s
    "run_ecosystem_review_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.5s · 3.05× 取整 · 不低于默认 300s
    "run_ecosystem_submit_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 2.3s · 3.05× 取整 · 不低于默认 300s
    "run_fluxonium_anchor_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.2s · 3.05× 取整 · 不低于默认 300s
    "run_four_layer_redline_gate_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 83.7s · 3.05× 取整 · 不低于默认 300s
    "run_gc_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.1s · 3.05× 取整 · 不低于默认 300s
    "run_gds_drc_semantics_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.4s · 3.05× 取整 · 不低于默认 300s
    "run_gds_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.1s · 3.05× 取整 · 不低于默认 300s
    "run_gdsfactory_bridge_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.1s · 3.05× 取整 · 不低于默认 300s
    "run_golden_product_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.1s · 3.05× 取整 · 不低于默认 300s
    "run_heavy_post_gate_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 1.0s · 3.05× 取整 · 不低于默认 300s
    "run_helper_dup_ratchet_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.6s · 3.05× 取整 · 不低于默认 300s
    "run_hier_gds_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.1s · 3.05× 取整 · 不低于默认 300s
    "run_hierarchy_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.8s · 3.05× 取整 · 不低于默认 300s
    "run_innovation_market_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.5s · 3.05× 取整 · 不低于默认 300s
    "run_io_grating_offset_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.1s · 3.05× 取整 · 不低于默认 300s
    "run_ir_d05_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.5s · 3.05× 取整 · 不低于默认 300s
    "run_ir_quantum_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.1s · 3.05× 取整 · 不低于默认 300s
    "run_ir_ring_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.5s · 3.05× 取整 · 不低于默认 300s
    "run_ir_solve_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.1s · 3.05× 取整 · 不低于默认 300s
    "run_ir_spec_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 2.2s · 3.05× 取整 · 不低于默认 300s
    "run_kernel_seal_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 6.3s · 3.05× 取整 · 不低于默认 300s
    "run_l1_agent_smoke.py": 300.0,
    "run_l1_spec_smoke.py": 120.0,
    # T7-B4 新增：183-run 实测 0.3s · 3.05× 取整 · 不低于默认 300s
    "run_large_scale_smoke.py": 300.0,
    # 🔴 v0.9.222 补登（B20 反向完备债清欠 · pre-existing）：`run_soc_s2_smoke` /
    #   `run_soc_s3_smoke` 自 S2/S3 建起即在 CORE_SMOKES，却**从未登记进本 override 表**
    #   ⇒ B20 盲区 2 项长期裸奔（同 v0.9.204 PS-M5 清欠族 / v0.9.211 PS-M9 族）。
    #   实测上界：s2 ≈1 s · s3 ≈7 s（纯 numpy + 懒加载，零网络零子进程）⇒ 300.0 s
    #   （不低于默认 300s 地板，≫3× 余量）。判据一字未改（纯耗时登记）。
    "run_soc_s2_smoke.py": 300.0,
    "run_soc_s3_smoke.py": 300.0,
    # 🔴 S4 规模爬升压力门（N=64 主权 mesh 构建 ~9min + C7 MVM + C8 GDS 装配数千波导）：
    #   作为**规模债照妖镜**刻意压 N=64（C6 复场可辨识条件化规模债即在此规模暴露）。
    #   🔴 v0.9.222 按超时预算棘轮纪律上调 2400 → **4200s（3.91×）**：v0.9.222 全量 CI core
    #   （314 成员 · 10 线程）实测上界 **1074.24s** ⇒ 2400s 仅 **2.234×** < 目标档 3× ⇒ B9 红
    #   （棘轮把「欠标定」按设计顶回给人）。一次给足 ≈3.8~4.5× ⇒ 取 4200s（3.91×）。
    #   判据一字未改（纯耗时上限），且属单调放宽（放宽上限不使已 PASS 项变 FAIL）。
    #   🔴 v0.9.238 再上调 4200 → **4500s（3.18×）**：跨轮实测上界漂到 **1416.2s**（机器抖动 +1.8%）
    #   ⇒ 4200s 仅 **2.966×** < 目标档 3× ⇒ B9 红（与 v0.9.222 同型：棘轮按设计顶回）。
    #   取 4500s（3.18×）。**仍只改耗时上限，物理判据一字未动。**
    "run_soc_s4_smoke.py": 5200.0,  # v0.9.420 实测上界 1511.87s ⇒ 3.44×
    "run_soc_s5_smoke.py": 2400.0,
    "run_soc_s5_ext_smoke.py": 2400.0,
    "run_soc_g6_tiling_smoke.py": 600.0,  # 🔴 G6 多核 array tiling（N=8 M=4 实测 ~1.4s，登记 600s 留慢机裕度；判据一字未改，纯耗时）
    "run_soc_g6_wdm_tdm_smoke.py": 600.0,  # 🔴 G6 WDM/TDM（N=8 W=4 K=4 实测数秒，登记 600s 留慢机裕度；判据一字未改，纯耗时）
    "run_soc_tapeout_signoff_smoke.py": 600.0,  # 🔴 G6 foundry DRC 闭集 signoff（N=16 实测 ~4s：S5 3.3s + 闭集 DRC <0.3s，登记 600s 留慢机裕度；判据一字未改，纯耗时）
    "run_soc_tapeout_signoff_deck_smoke.py": 600.0,  # 🔴 G6 NDA deck 替换机制（N=16 实测 ~4s：S5 3.3s + 闭集/替换 DRC <0.3s + 反向探针，登记 600s 留慢机裕度；判据一字未改，纯耗时）
    "run_soc_pdk_integration_smoke.py": 600.0,  # 🔴 S5-ext 真实 PDK 对接机制（N=16 实测 ~4s：S5 3.3s + 4 foundry 注册表 + 模板/更严 PDK 符合性 + 反向探针，登记 600s 留慢机裕度；判据一字未改，纯耗时）
    # T7-B4 新增：183-run 实测 18.7s · 3.05× 取整 · 不低于默认 300s
    "run_layout_sim_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.1s · 3.05× 取整 · 不低于默认 300s
    "run_link_loss_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.1s · 3.05× 取整 · 不低于默认 300s
    "run_link_m1_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.1s · 3.05× 取整 · 不低于默认 300s
    "run_link_m2_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.5s · 3.05× 取整 · 不低于默认 300s
    "run_link_m3_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.5s · 3.05× 取整 · 不低于默认 300s
    "run_link_m4_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.1s · 3.05× 取整 · 不低于默认 300s
    "run_llm_proposer_value_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.1s · 3.05× 取整 · 不低于默认 300s
    "run_loss_engine_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 35.7s · 3.05× 取整 · 不低于默认 300s
    "run_lvs_cross_equiv_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.5s · 3.05× 取整 · 不低于默认 300s
    "run_lvs_smoke.py": 300.0,
    # ⚠️ v0.9.128 决策（T1.3/G4）：`run_lvs_geom_smoke.py` **故意不入本表** ——
    #   实测 **0.29s**，比默认兜底 300s 低 3 个数量级；本表语义是「实测耗时 + 安全
    #   边际，防慢机器上偶发 TIMEOUT」，给一个 0.3s 的项配行只制造审计噪声，不改变
    #   任何实际保护（它仍受全局默认 300s 兜底）。
    #   🔴 为什么不是「随手加一行」：本表的成立基础是**一次真实全量实测**（见上方
    #   T7-B4 那段「183-run 实测 X s」注释）——基线行（`lda/timeout_budget_baseline.json`）
    #   必须有本轮实测样本，B5 会拦未登记项。给单项补行只能用**非全量样本**，
    #   却会把「基线过期」标记 `core_smokes_at_measurement` 一并刷新 ⇒ 制造「半拉子账」。
    #   ⇒ 本项按 T7-B4 **之后**入 core 的 10 条同例处理（`run_wdm_mesh_pnr_smoke.py` /
    #     `run_compiler_frontend_smoke.py` / `run_loss_aware_compile_smoke.py` … 均未入表）。
    #   若日后要做「CI core 全量接入棘轮」（T7-B4 式清扫），须以一次真实全量回归的实测
    #   为**全部**缺项统一补行，**不要手填数字**（B10 就是「改预算必刷新基线」的锁）。
    # T7-B4 新增：183-run 实测 0.5s · 3.05× 取整 · 不低于默认 300s
    "run_maturity_baseline_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 3.8s · 3.05× 取整 · 不低于默认 300s
    "run_mcp_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.1s · 3.05× 取整 · 不低于默认 300s
    "run_mixed_system_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 8.2s · 3.05× 取整 · 不低于默认 300s
    "run_mmi_eme_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.1s · 3.05× 取整 · 不低于默认 300s
    "run_model_class_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.1s · 3.05× 取整 · 不低于默认 300s
    "run_multiqubit_fidelity_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.2s · 3.05× 取整 · 不低于默认 300s
    "run_multiqubit_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 2.2s · 3.05× 取整 · 不低于默认 300s
    "run_mzi_anchor_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.1s · 3.05× 取整 · 不低于默认 300s
    "run_nlp_requirement_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.1s · 3.05× 取整 · 不低于默认 300s
    "run_noncore_reason_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 1.8s · 3.05× 取整 · 不低于默认 300s
    "run_optional_import_guard_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.5s · 3.05× 取整 · 不低于默认 300s
    "run_p0_count_guard_sync_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.5s · 3.05× 取整 · 不低于默认 300s
    "run_packaging_tolerance_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 25.5s · 3.05× 取整 · 不低于默认 300s
    "run_parallel_routing_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.1s · 3.05× 取整 · 不低于默认 300s
    "run_parasitic_rc_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.1s · 3.05× 取整 · 不低于默认 300s
    "run_pareto_rank_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 23.0s · 3.05× 取整 · 不低于默认 300s
    "run_pdk_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 35.9s · 3.05× 取整 · 不低于默认 300s
    "run_pipeline_multidevice_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.1s · 3.05× 取整 · 不低于默认 300s
    "run_pipeline_realize_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 12.0s · 3.05× 取整 · 不低于默认 300s
    "run_pipeline_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.1s · 3.05× 取整 · 不低于默认 300s
    "run_primitives_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.1s · 3.05× 取整 · 不低于默认 300s
    "run_production_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.1s · 3.05× 取整 · 不低于默认 300s
    "run_proposal_compiler_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.5s · 3.05× 取整 · 不低于默认 300s
    "run_provenance_audit.py": 300.0,
    # T7-B4 新增：183-run 实测 0.7s · 3.05× 取整 · 不低于默认 300s
    "run_public_write_limit_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 1.9s · 3.05× 取整 · 不低于默认 300s
    "run_pyflakes_ratchet_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.1s · 3.05× 取整 · 不低于默认 300s
    "run_qeda_depth_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.1s · 3.05× 取整 · 不低于默认 300s
    "run_qeda_topology_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 2.4s · 3.05× 取整 · 不低于默认 300s
    "run_qres_anchor_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.4s · 3.05× 取整 · 不低于默认 300s
    "run_quantum_design_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.6s · 3.05× 取整 · 不低于默认 300s
    "run_quantum_devices_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.1s · 3.05× 取整 · 不低于默认 300s
    "run_qubit_resonator_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 1.5s · 3.05× 取整 · 不低于默认 300s
    "run_quickverify_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.1s · 3.05× 取整 · 不低于默认 300s
    "run_readout_chain_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.1s · 3.05× 取整 · 不低于默认 300s
    "run_readout_fidelity_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 70.5s · 3.05× 取整 · 不低于默认 300s
    # 🔴 v0.9.257：跨轮 66 轮实测上界升至 **101.75s** ⇒ 300s 掉到 2.948×（<3× 目标）⇒
    #   按「≥3 × 跨轮上界」上调到 **330s = 3.243×**（**只抬耗时上限 · 不动任何物理判据**）。
    "run_redteam_adjudication_smoke.py": 330.0,
    # T7-B4 新增：183-run 实测 0.1s · 3.05× 取整 · 不低于默认 300s
    "run_redteam_automation_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.1s · 3.05× 取整 · 不低于默认 300s
    "run_redteam_cron_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.1s · 3.05× 取整 · 不低于默认 300s
    "run_redteam_llm_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.1s · 3.05× 取整 · 不低于默认 300s
    "run_redteam_probe_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.7s · 3.05× 取整 · 不低于默认 300s
    "run_requires_python_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.9s · 3.05× 取整 · 不低于默认 300s
    "run_ring_double_verify_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 1.0s · 3.05× 取整 · 不低于默认 300s
    "run_ring_fdtd_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 45.0s · 3.05× 取整 · 不低于默认 300s
    "run_router_p1_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.1s · 3.05× 取整 · 不低于默认 300s
    "run_s8_anchor_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 46.6s · 3.05× 取整 · 不低于默认 300s
    "run_scale_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.1s · 3.05× 取整 · 不低于默认 300s
    "run_second_tier_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.5s · 3.05× 取整 · 不低于默认 300s
    "run_self_certified_lock_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 1.1s · 3.05× 取整 · 不低于默认 300s
    "run_shelf_listing_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.7s · 3.05× 取整 · 不低于默认 300s
    "run_shelf_taxonomy_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.2s · 3.05× 取整 · 不低于默认 300s
    "run_smoke_isolation_ratchet_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.2s · 3.05× 取整 · 不低于默认 300s
    "run_solver_writer_sandbox_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.7s · 3.05× 取整 · 不低于默认 300s
    "run_sovereign_evidence_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 11.1s · 3.05× 取整 · 不低于默认 300s
    "run_spectrum_loop_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.1s · 3.05× 取整 · 不低于默认 300s
    "run_spice_netlist_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 2.2s · 3.05× 取整 · 不低于默认 300s
    "run_statistical_anchor_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.7s · 3.05× 取整 · 不低于默认 300s
    "run_stats_nav_wiring_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.1s · 3.05× 取整 · 不低于默认 300s
    "run_store_auth_gate_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 1.3s · 3.05× 取整 · 不低于默认 300s
    "run_store_flow_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 1.0s · 3.05× 取整 · 不低于默认 300s
    "run_store_guide_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.5s · 3.05× 取整 · 不低于默认 300s
    "run_system_budget_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.1s · 3.05× 取整 · 不低于默认 300s
    "run_system_types_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 16.1s · 3.05× 取整 · 不低于默认 300s
    "run_t1_reverse_bias_limitation_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.1s · 3.05× 取整 · 不低于默认 300s
    "run_t1b_devsim_cold_backup_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 50.2s · 3.05× 取整 · 不低于默认 300s
    "run_t1b_drift_diffusion_2d_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.1s · 3.05× 取整 · 不低于默认 300s
    "run_t1b_drift_diffusion_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.2s · 3.05× 取整 · 不低于默认 300s
    "run_t1c_w5_detector_bandwidth_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.2s · 3.05× 取整 · 不低于默认 300s
    "run_t1c_w6_apd_avalanche_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 2.4s · 3.05× 取整 · 不低于默认 300s
    "run_t2_anchor_upgrade_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.5s · 3.05× 取整 · 不低于默认 300s
    "run_tapeout_fullchain_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.5s · 3.05× 取整 · 不低于默认 300s
    "run_tapeout_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 1.1s · 3.05× 取整 · 不低于默认 300s
    "run_three_class_consistency_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.5s · 3.05× 取整 · 不低于默认 300s
    "run_timeout_budget_ratchet_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 1.7s · 3.05× 取整 · 不低于默认 300s
    "run_torch_numba_optional_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.4s · 3.05× 取整 · 不低于默认 300s
    "run_transmon_double_verify_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.1s · 3.05× 取整 · 不低于默认 300s
    "run_tunable_wdm_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 33.1s · 3.05× 取整 · 不低于默认 300s
    "run_verify_voxel_pipeline_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 8.3s · 3.05× 取整 · 不低于默认 300s
    "run_verify_waveguide_2d_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.1s · 3.05× 取整 · 不低于默认 300s
    "run_wdm_coupler_grid_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.1s · 3.05× 取整 · 不低于默认 300s
    "run_wdm_coupler_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.1s · 3.05× 取整 · 不低于默认 300s
    "run_wdm_coupler_wl_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.1s · 3.05× 取整 · 不低于默认 300s
    "run_wdm_depth_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.1s · 3.05× 取整 · 不低于默认 300s
    "run_wdm_system_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 18.1s · 3.05× 取整 · 不低于默认 300s
    "run_webui_api_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.5s · 3.05× 取整 · 不低于默认 300s
    "run_webui_tapeout_drc_smoke.py": 300.0,
    # T7-B4 新增：183-run 实测 0.5s · 3.05× 取整 · 不低于默认 300s
    # T7-B4 新增：183-run 实测 0.5s · 3.05× 取整 · 不低于默认 300s
    "run_webui_verification_ledger_smoke.py": 300.0,
    # ══════════════════════════════════════════════════════════════════════
    # 🔴 §7「默认口径盲区」清偿（D-146 · 2026-09-29 · CI core 226）
    #
    # 旧口径：**不在本表**的 CORE_SMOKES 成员走批次默认 `--timeout 300s`，
    #   而 B5~B10 只看"覆盖表 × 基线"两张表 ⇒ 盲区对门禁完全不可见
    #   （v0.9.118 时 14/183 → v0.9.132 时 184/200 → 本波 185/226）。
    # 清偿口径：把盲区 41 项按**它们实际生效的预算 300s** 登记（= 原生效值，
    #   **既不收紧也不放宽**），仅消除"看不见"。**不手调预算**——遵循
    #   v0.9.129 T1.2 / T7-B4 先例（「小项手补预算行只制造审计噪声」）。
    # 配套：棘轮加 **B20 覆盖反向完备**（CORE_SMOKES ⊆ 本表，否则红）
    #   ⇒ 新 smoke 不登记即红，盲区不再复发。
    # 实测：3 轮 @10 线程（复刻 `_child_env()`）· 每行注释给跨轮上界。
    # 最低余量 = run_ring_kappa_calib_smoke 57.60s ⇒ 300/57.60 = **5.21×**（≥3× 目标）。
    # ══════════════════════════════════════════════════════════════════════
    # 🔴 光子传感器新征程 PS-M2/M3/M4 守卫盲区清偿（v0.9.203 · CI core 287→288）：
    #   run_ps_m2/m3/m4_smoke 此前进 CORE_SMOKES 但漏登本表 ⇒ B20 盲区 2~3 项。
    #   三项均纯 stdlib、实测 <1s（远低默认 300s），按 §7 同口径以 300.0 登记
    #   （实际生效预算，既不收紧也不放宽），消除盲区、满足 B20 反向完备。
    # 实测上界 27.28s（3 轮 max · 本机 @1T；@10T 预算由 ci_core_batched 基线复测记录）
    "run_ps_m0_smoke.py": 300.0,
    # 实测上界 <1s（纯标准库 · 远低于默认 300s）
    "run_ps_m2_smoke.py": 300.0,
    # 实测上界 <0.5s（纯标准库 · 远低于默认 300s）
    "run_ps_m3_smoke.py": 300.0,
    # 实测上界 <0.5s（纯标准库 · 远低于默认 300s）
    "run_ps_m4_smoke.py": 300.0,
    # 实测上界 <2s（纯标准库 · 远低于默认 300s）
    "run_ps_m5_smoke.py": 300.0,
    # 实测上界 <1s（纯标准库 + numpy · 远低于默认 300s）
    "run_ps_m6_smoke.py": 300.0,
    # FV 求解器需 scipy；实测上界 ~s 级（scipy 齐备的 3.14.3）
    "run_ps_m8_smoke.py": 300.0,
    # 实测上界 <1s（纯标准库 + lazy import lda_l2/lda_pdk；远低于默认 300s）
    "run_ps_m1_smoke.py": 300.0,
    # 几何/DRC/PDK 段纯标准库；golden 段现算 FV 本征（scipy）⇒ 实测 ~30s（3.14.3）
    "run_ps_m9_smoke.py": 300.0,
    # 实测上界 <1s（纯标准库；对拍时 lazy import lda_l2 · 远低于默认 300s）
    "run_sensor_panel_smoke.py": 300.0,
    # 实测上界 <0.5s（纯函数 + monkeypatch · 远低于默认 300s）
    "run_perf_bench_median_smoke.py": 300.0,
    # 实测上界 57.60s（3 轮 max · @10T）
    "run_ring_kappa_calib_smoke.py": 300.0,
    # 实测上界 24.13s（3 轮 max · @10T）
    "run_schip_s5_smoke.py": 300.0,
    # 实测上界 21.64s（3 轮 max · @10T）
    "run_cli_build_smoke.py": 300.0,
    # 实测上界 17.55s（3 轮 max · @10T）
    "run_cpml_absorber_smoke.py": 300.0,
    # 实测上界 192.3s（2026-10-02 全量回扫 · @10T；旧注释写 14.39s 已随
    # 交叉验证网格扩容失效）⇒ 提到 **900s**（≈4.7×）。
    "run_cross_solver_matrix_smoke.py": 900.0,
    # 实测上界 5.72s（3 轮 max · @10T）
    "run_p2_usability_smoke.py": 300.0,
    # 实测上界 5.39s（3 轮 max · @10T）
    "run_yield_fault_tolerance_smoke.py": 300.0,
    # 实测上界 4.27s（3 轮 max · @10T）
    "run_rect_mesh_smoke.py": 300.0,
    # 实测上界 3.13s（3 轮 max · @10T）
    "run_loss_budget_smoke.py": 300.0,
    # 实测上界 2.19s（3 轮 max · @10T）
    "run_schip_s4_smoke.py": 300.0,
    # 实测上界 2.16s（3 轮 max · @10T）
    "run_dispersive_smoke.py": 300.0,
    # 实测上界 2.01s（3 轮 max · @10T）
    "run_submanifold_smoke.py": 300.0,
    # 实测上界 1.83s（3 轮 max · @10T）
    "run_photon_hardware_smoke.py": 300.0,
    # 实测上界 1.38s（3 轮 max · @10T）
    "run_temporal_mesh_smoke.py": 300.0,
    # 实测上界 1.27s（3 轮 max · @10T）
    "run_schip_s3_smoke.py": 300.0,
    # 实测上界 1.19s（3 轮 max · @10T）
    "run_mesh_tiling_smoke.py": 300.0,
    # 实测上界 1.03s（3 轮 max · @10T）
    "run_quantum_scale_bench_smoke.py": 300.0,
    # 实测上界 1.01s（3 轮 max · @10T）
    "run_design_tapeout_smoke.py": 300.0,
    # 实测上界 0.86s（3 轮 max · @10T）
    "run_il_basis_platform_smoke.py": 300.0,
    # 实测上界 0.83s（3 轮 max · @10T）
    "run_real_machine_oracle_contract_smoke.py": 300.0,
    # 实测上界 <1s（3 轮 max · @10T）
    "run_real_machine_oracle_example_smoke.py": 300.0,
    # 实测上界 <1s（3 轮 max · @10T）
    "run_real_machine_oracle_import_boundary_smoke.py": 300.0,
    # 实测上界 0.80s（3 轮 max · @10T）
    "run_adversarial_scoring_smoke.py": 300.0,
    # 实测上界 0.68s（3 轮 max · @10T）
    "run_calibration_protocol_smoke.py": 300.0,
    # 实测上界 0.61s（3 轮 max · @10T）
    "run_compiler_frontend_smoke.py": 300.0,
    # 实测上界 0.58s（3 轮 max · @10T）
    "run_lvs_geom_smoke.py": 300.0,
    # 实测上界 0.52s（3 轮 max · @10T）
    "run_polygon_voxel_smoke.py": 300.0,
    # 实测上界 0.47s（3 轮 max · @10T）
    "run_quantum_calib_bench_smoke.py": 300.0,
    # 实测上界 0.45s（3 轮 max · @10T）
    "run_schip_s2_smoke.py": 300.0,
    # 实测上界 0.45s（3 轮 max · @10T）
    "run_platform_loss_basis_smoke.py": 300.0,
    # 实测上界 0.45s（3 轮 max · @10T）
    "run_optical_pareto_smoke.py": 300.0,
    # 实测上界 0.44s（3 轮 max · @10T）
    "run_ring_weight_bank_smoke.py": 300.0,
    # 实测上界 0.40s（3 轮 max · @10T）
    "run_qchip_case_smoke.py": 300.0,
    # 实测上界 0.40s（3 轮 max · @10T）
    "run_wdm_shared_mesh_smoke.py": 300.0,
    # 实测上界 0.40s（3 轮 max · @10T）
    "run_loss_aware_compile_smoke.py": 300.0,
    # 实测上界 0.39s（3 轮 max · @10T）
    "run_schip_s1_smoke.py": 300.0,
    # 实测上界 0.39s（3 轮 max · @10T）
    "run_drc_loss_per_mode_smoke.py": 300.0,
    # 实测上界 0.39s（3 轮 max · @10T）
    "run_nonvolatile_weight_backend_smoke.py": 300.0,
    # 实测上界 0.37s（3 轮 max · @10T）
    "run_eic_behavioral_smoke.py": 300.0,
    # 实测上界 0.36s（3 轮 max · @10T）
    "run_wdm_mesh_pnr_smoke.py": 300.0,
    # 实测上界 0.36s（3 轮 max · @10T）
    "run_wdm_channel_plan_smoke.py": 300.0,
    # 实测上界 0.35s（3 轮 max · @10T）
    "run_loqc_states_smoke.py": 300.0,
    # 实测上界 0.31s（3 轮 max · @10T）
    "run_dmm_scorecard_smoke.py": 300.0,
    # 🔴 B20 盲区清偿（E1 电子计算征程 + M2–M5 光计算 + 守卫 · 2026-09-30）：
    #   上述 9 项加入 CORE_SMOKES 时未登记本表 ⇒ B20 盲区。现按「实际生效预算 300s」
    #   登记（= 原生效值，不收紧不放宽 · 仅消除看不见）。实测上界均 <45s ⇒ 300s 余量 ≥7×。
    #   实测上界 1.69s（单测 · @本机）
    "run_cuda_venv_selfcheck_smoke.py": 300.0,
    # 实测上界 0.15s（单测）
    "run_dead_assert_guard_smoke.py": 300.0,
    # E1 电子计算征程基座门禁（D-150）· 实测上界 0.25s（单测）
    "run_ecore_e1_smoke.py": 300.0,
    # E2 电子计算征程参数化 MVM 交叉阵列门禁（D-151）· 实测上界 0.25s（单测）
    "run_ecore_e2_smoke.py": 300.0,
    # E3 电子计算征程 MVM 数据通路门禁（D-152）· 实测上界 0.24s（单测）
    "run_ecore_e3_smoke.py": 300.0,
    # E4 电子计算征程规模对标门禁（D-153）· 实测上界 10.3s（单测）
    "run_ecore_e4_smoke.py": 300.0,
    # E5 电子计算征程平台能力硬化门禁（D-154）· 实测上界 0.22s（单测）
    "run_ecore_capability_guard_smoke.py": 300.0,
    # S2 Liberty 子集解析器门禁（D-248 · B2/S2）· 实测上界 <1s（@本机）
    "run_ecore_s2_smoke.py": 120.0,
    # S3 LEF 子集解析器门禁（B2/S3 · 几何落地）· 实测上界 <30s（@本机）
    "run_ecore_s3_smoke.py": 120.0,
    # S4 结构级 Verilog 子集解析器门禁（B2/S3 · 门级网表入口）· 实测上界 <30s（@本机）
    "run_ecore_s4_smoke.py": 120.0,
    # S5 DEF 子集解析器门禁（B2/S3 · 布局布线结果）· 实测上界 <30s（@本机）
    "run_ecore_s5_smoke.py": 120.0,
    # B3 数字链干线门禁（S3→B3 · c17 端到端）· 实测上界 <120s（@本机）
    "run_ecore_s6_smoke.py": 120.0,
    # B4 对拍框架门禁（S4 · 差异表 + 归因 + 跨进程可复现）· 实测上界 <30s（@本机）
    "run_ecore_s7_smoke.py": 120.0,
    # S8 网覆盖完备门禁（v0.9.374）· 实测上界 <2s（@本机）
    "run_ecore_s8_smoke.py": 120.0,
    # S9 主链 LVS 适配器门禁（v0.9.375）· 实测上界 <2s（@本机）
    "run_ecore_s9_smoke.py": 120.0,
    # S10 单端点网三分类门禁（v0.9.379）· 实测上界 <2s（@本机 · 三轮 0.31/0.31/0.32）
    "run_ecore_s10_smoke.py": 120.0,
    # S11 pad 落点负结果门禁（v0.9.380）· 实测上界 <3s（@本机）
    "run_ecore_s11_smoke.py": 120.0,
    # S12 M1 出口判据门禁（v0.9.381）· 实测上界 <3s（@本机）
    "run_ecore_s12_smoke.py": 120.0,
    # S13 B1 四项零风险判据（v0.9.384）· 实测上界 <1s（@本机）
    "run_ecore_s13_smoke.py": 120.0,
    # MEM1 对外声明门禁（v0.9.420）· 实测上界 <1s（@本机）
    "run_ecore_m1_smoke.py": 120.0,
    # MEM2 结构变换 + 代理核对门禁（v0.9.422）· 实测上界 <1s（@本机）
    "run_ecore_m2_smoke.py": 120.0,
    # MEM3 边界声明总线门禁（v0.9.423）· 实测上界 <1s（@本机）
    "run_mem3_smoke.py": 120.0,
    # 基础复用度量门禁（S5 · R1/R2/R3 + 冻结债务表）· 实测上界 <30s（@本机）
    "run_ecore_reuse_metrics_smoke.py": 120.0,
    # E 征程收官 · 电子计算芯片案例卡 WebUI 门禁（D-155）· 实测上界 0.1s（单测）
    "run_ecore_case_smoke.py": 300.0,
    # E6 电子计算征程版图与几何签核门禁（D-156）· 实测上界 0.36s（3 轮 max · @本机）
    "run_ecore_e6_smoke.py": 300.0,
    # E7 电子计算征程寄生提取与后仿门禁（D-157）· 实测上界 1.73s（3 轮 max · @本机）
    "run_ecore_e7_smoke.py": 300.0,
    # E8 电子计算征程失配/噪声/校准门禁（D-158）· 实测上界 0.97s（3 轮 max · @本机）
    "run_ecore_e8_smoke.py": 300.0,
    # E9 电子计算征程千级阵列规模压力与诚实对标门禁（D-159）· 实测上界 2.13s（3 轮 max · @本机）
    "run_ecore_e9_smoke.py": 300.0,
    # E11-a 电子计算征程红线口径防漂移门禁（D-161）· 实测上界 0.26s（3 轮 max · @本机）
    "run_ecore_redline_scope_smoke.py": 300.0,
    # E11-c 电子计算征程器件级内核桥门禁（D-163）· 实测上界 2.96s（3 轮 max · @本机）
    "run_ecore_e11_smoke.py": 300.0,
    # E11-d 电子计算征程器件级失效边界门禁（D-164）· 实测上界 5.08s（3 轮 max · @本机）
    "run_ecore_e11d_smoke.py": 300.0,
    # E12 电子计算征程 2D MOS 求解器门禁（D-166…D-168）· 实测上界见基线行（约 2 分钟级）
    "run_ecore_e12_smoke.py": 300.0,
    # E13 电子计算征程 2D MOS 输运门禁（D-170…D-172）· 实测上界见基线行
    "run_ecore_e13_smoke.py": 300.0,
    # E14 电子计算征程 真转换器/行驱动门禁（D-174…D-176）· 实测上界见基线行（秒级）
    "run_ecore_e14_smoke.py": 300.0,
    # E15 电子计算征程 端到端误差预算链门禁（D-180）· 实测 ~0.9s ⇒ 余量 333×
    "run_ecore_e15_smoke.py": 300.0,
    # E16 电子计算征程 权重编程通路门禁（D-181…D-183）· 实测 ~3.11s（600-trial 端到端 MC）
    "run_ecore_e16_smoke.py": 300.0,
    # E17 电子计算征程 时序 / 时钟预算链门禁（D-185…D-187）· 实测上界见基线行（亚秒级）
    "run_ecore_e17_smoke.py": 300.0,
    # E18 电子计算征程 列侧共享与架构权衡门禁（D-191）· 实测上界见基线行（亚秒级）
    "run_ecore_e18_smoke.py": 300.0,
    # E19 电子计算征程 列侧共享的动态代价门禁（D-194）· 实测上界 0.170s ⇒ 余量 1764×
    "run_ecore_e19_smoke.py": 300.0,
    # E20 电子计算征程 规模/误差口径归零门禁（D-195）· 实测 9.43s（含 E15 全链 4 档扫描）
    #   ⇒ 余量 31×；**重**在 max_scale_full_chain 的扫描（scan_hi=256 × 4 档预算 × 2 次）
    "run_ecore_e20_smoke.py": 300.0,
    # E21 能效口径门禁（D-196）· 实测 ~0.6s（纯功耗算术，无扫描）
    "run_ecore_e21_smoke.py": 300.0,
    # E22 器件族门禁（D-197）· 实测 ~1s（含 4 族 × 6 档能效扫描）
    "run_ecore_e22_smoke.py": 300.0,
    # E23 外围能耗门禁（D-198）· 实测 ~0.9s（含阶梯 5 步 × 逐方案重算）
    "run_ecore_e23_smoke.py": 300.0,
    # E24 ADC 架构门禁（D-199）· 实测 ~0.3s
    "run_ecore_e24_smoke.py": 300.0,
    # E25 可信度校准门禁（D-200）· 实测 ~0.3s
    "run_ecore_e25_smoke.py": 300.0,
    # E26 ADC 四项预算门禁（D-201）· 实测 ~0.4s（纯解析，无扫描）
    "run_ecore_e26_smoke.py": 300.0,
    # E27 N×K 联合规模门禁（D-202）· 实测 ~1.1s（含 E15 扫 N 4 档）
    "run_ecore_e27_smoke.py": 300.0,
    # E28 行线电阻门禁（D-203）· 实测 ~4.5s（含 E15 扫 N 6 档 + 12 项自检）
    "run_ecore_e28_smoke.py": 300.0,
    # E29 版图可行性门禁（D-204）· 实测 ~5.3s（含 DRC 矩阵 N≤26 + 线宽扫描 6 档）
    "run_ecore_e29_smoke.py": 300.0,
    # E30 层栈扩展门禁（D-205）· 实测 ~0.7s（DRC 锁 N=8）
    "run_ecore_e30_smoke.py": 300.0,
    # E31 换层签核门禁（D-206）· 实测 ~2.3s（签核矩阵锁 N=4 + 6 探针）
    "run_ecore_e31_smoke.py": 300.0,
    # E32 空间索引门禁（D-207）· 实测 ~9s（含 N=87 的 143,985 元素 DRC+LVS）
    "run_ecore_e32_smoke.py": 300.0,
    # E33 流程编排门禁（D-208）· 实测 ~23.6s（含 N=87 全链：几何+DRC+LVS+5.8MB GDS）
    "run_ecore_e33_smoke.py": 300.0,
    # E34 数字链门禁（D-216）· 实测 ~1.1s（六层自检 + 1500 拍锁步 · 1284 门网表）
    "run_ecore_e34_smoke.py": 120.0,
    # E35 P&R 门禁（D-220 区）· 跨轮实测上界 100.9s（v0.9.420 全量 10 线程 · 旧基线 ~35s）
    #   ⇒ 360s 留 3.57× 余量（棘轮要求 ≥3×；只改运行预算，物理判据一位未动）
    "run_ecore_e35_smoke.py": 360.0,
    # E36 P&R 深化门禁（D-220~D-223）· 跨轮实测上界 134.0s（v0.9.420 全量 10 线程 · 旧 ~64s）
    #   ⇒ 480s 留 3.58× 余量（同上）
    "run_ecore_e36_smoke.py": 480.0,
    # E37 校验器硬化 + track 负结果门禁（D-224）· 实测 ~154.7s（track_route + fast_drc on ~10k shapes
    #   ~37s + run_drc/run_lvs 与 fast 逐位对拍 + 四突变探针）⇒ 500s 留 ~3.23× 余量
    "run_ecore_e37_smoke.py": 630.0,  # v0.9.420 实测上界 182.1s ⇒ 3.46×
    # E38a 网格迷宫路由器门禁（D-225）· 实测 ~34s（控制组合成路由 + 真实布局路由 + ×1~×3 密度扫描 + 探针）
    "run_ecore_e38_smoke.py": 150.0,  # v0.9.420 实测上界 40.51s ⇒ 3.70×
    # E38b R&R + 密度曲线门禁（D-226）· 实测 ~69s（×1~×4 全量密度扫描 + R&R + 层对比），预算 220s 留 ~3.20×
    "run_ecore_e38b_smoke.py": 270.0,  # v0.9.420 实测上界 75.07s ⇒ 3.60×
    # E38c 真实单元面积门禁（D-227）· 实测 ~63s（realistic 2L+4L 布线 + 摆放），预算 200s 留 ~3.2×
    "run_ecore_e38c_smoke.py": 240.0,  # v0.9.420 实测上界 66.93s ⇒ 3.59×
    # E38d 引脚接入+线距联调门禁（D-228）· 实测 ~112s（联调真实布线 ~75s + 仅真实单元 ~15s + 符号单调探针），预算 350s 留 ~3.1×
    "run_ecore_e38d_smoke.py": 410.0,  # v0.9.420 实测上界 117.11s ⇒ 3.50×
    # E38e 摊开边界+失败诊断门禁（D-229）· 实测 ~445s（K=1 精确 ~92s + K=2 精确 ~350s + 紧预算探针 + 符号探针），
    #   预算 1400s 留 ~3.1×。K≥3（~15min/点）不入表：只作离线一次性测量。
    "run_ecore_e38e_smoke.py": 1400.0,
    # E38f 破墙 R&R 门禁（D-230）· 实测 ~263s（贪心 ~77s + tunnel 40 次 ~90s + frontier 12 次 ~80s + 符号探针），
    #   预算 900s 留 ~3.42×。corridor 策略的 120 次离线测量（0 命中）不进表。
    "run_ecore_e38f_smoke.py": 900.0,
    # E38g 全局协商 PathFinder 门禁（D-231）· 实测 ~60s（符号确定性/记账/控制组 ~30s + 真实采样协商 ~28s），
    # 留余量。只复算**机制**，全量 PF vs 贪心对照为离线测量（存 PF_K*_OFFLINE，断言在门禁内）。
    "run_ecore_e38g_smoke.py": 200.0,
    # E39 多 track 通道路由几何判据（A2）· 纯组合亚秒级（实测 ~0.21s），预算 60s 留 ~290×
    "run_ecore_e39_smoke.py": 60.0,
    "run_ecore_e40_smoke.py": 60.0,
    "run_ecore_e41_smoke.py": 60.0,
    "run_ecore_e42_smoke.py": 60.0,
    "run_ecore_e43_smoke.py": 60.0,
    "run_ecore_e44_smoke.py": 60.0,
    "run_ecore_e45_smoke.py": 60.0,
    # E47 多角 PVT 延迟窗口 · 纯浮点组合，实测 ~0.28s（三轮 0.2683/0.2708/0.2754）⇒ 预算 60s 留 ~218×
    "run_ecore_e47_smoke.py": 60.0,
    # E48 M2 逃逸走线 · 组合几何，实测 ~0.28s（三轮 0.2801/0.2811/0.283）⇒ 预算 60s 留 ~212×
    "run_ecore_e48_smoke.py": 60.0,
    # E49 规模上探 · 7 档阶梯 + 探针，实测 ~2.9s（三轮 2.8833/2.9052/2.9153）⇒ 预算 120s 留 ~41×
    "run_ecore_e49_smoke.py": 120.0,
    # E50 宽度/通道二维扫 · 28 档网格 + 探针，实测 ~12.8s（三轮 12.6952/12.8014/12.8046）⇒ 预算 180s 留 ~14×
    "run_ecore_e50_smoke.py": 180.0,
    # E51 行内布线可行性 · 5 档通道扫 + 2 档 cols，实测 ~5.8s（三轮 5.7548/5.7784/5.7844）⇒ 预算 180s 留 ~31×
    "run_ecore_e51_smoke.py": 180.0,
    # E52 节点参数化 · 纯几何派生，实测 ~0.65s（三轮 0.6434/0.6444/0.6498）⇒ 预算 120s 留 ~185×
    "run_ecore_e52_smoke.py": 120.0,
    # E53 HD 库 + 行内布线 · 4 档阶梯 + 双探针，实测 ~0.69s（三轮 0.6872/0.6817/0.6913）⇒ 预算 240s 留 ~347×
    "run_ecore_e53_smoke.py": 240.0,
    # E54 DFF · 22T 版图 + 开关级仿真，实测 ~0.27s（三轮 0.271/0.2712/0.2709）⇒ 预算 120s 留 ~442×
    "run_ecore_e54_smoke.py": 120.0,
    # E55 单元内部图形接入 DRC · 标签+拼接+联合签核，实测 ~0.19s ⇒ 预算 120s 留 ~630×
    "run_ecore_e55_smoke.py": 120.0,
    # S1 统一数据模型 · 六类对象 + 适配器 + 引脚⇄金属体检，实测 ~0.28s ⇒ 预算 120s 留 ~430×
    "run_l2_model_smoke.py": 120.0,
    # WebUI 入口可达性门禁（v0.9.160）· 纯文本解析，实测 ~0.22s ⇒ 余量 545×
    # 🔴 v0.9.186：新增「标准 JSON 出口」门禁（`run_webui_json_hard_smoke.py`,
    #   13 判据 + 4 道突变探针；因浏览器 JSON.parse 崩于 `-Infinity` 而立）。
    #   2026-10-03 入 CORE_SMOKES 时**漏登本表** ⇒ B20 反向完备当场报「盲区 1 项」。
    #   这是护栏本职抓到的真红（新 smoke 不登预算 ⇒ 走默认 300s、B5~B10 看不见它），
    #   **不是**假红。实测 5.87s ⇒ 120.0s ≈ 20.4× 余量，与同族秒级 webui 门（120.0）
    #   同档。判据一字未改，仅按「≥3 × 跨轮实测上界」单调放宽耗时上限。
    "run_webui_json_hard_smoke.py": 120.0,
    "run_webui_entry_smoke.py": 120.0,
    # 光子计算 SoC 案例卡跨源一致性 + 前端取值路径门禁（v0.9.213）：轻量 import lda_l2 常量
    # + 纯文本解析，实测上界 <2s（跨源对拍 + 前端源码扫描），120.0s ≈ 60× 余量
    "run_soc_ui_smoke.py": 120.0,
    # WebUI 案例卡前端取值路径门禁（v0.9.169 · D-193）· 纯文本解析（不执行 JS），实测 ~0.19s
    "run_webui_ecore_render_path_smoke.py": 120.0,
    # 阶段 4 · L6 参考设计门禁（W4-1 混合加速器）· 实测上界 <2s（14 自检含 3 次全量 run_reference + 3 探针）
    "run_ai_accel_ref_smoke.py": 300.0,
    # 阶段 4 案例卡门禁（W4-2 accel_demo）· 实测上界 <1s（缓存现算 + 前端源码扫描）
    "run_accel_case_smoke.py": 300.0,
    # v0.9.172 D4 交付扩面门禁：纯标准库几何 + DRC/LVS，实测上界 <1s
    "run_d4_domain_smoke.py": 300.0,
    # v0.9.172 D4 扩面案例卡门禁：缓存现算 + 前端源码扫描，实测上界 <1s
    "run_d4_case_smoke.py": 300.0,
    # 新征程 光联接模块 M0+M1 案例卡前端取值路径 + onclick 门禁：纯文本解析（不执行 JS），实测 ~4.1s
    "run_webui_oi_render_path_smoke.py": 120.0,
    # 光联接模块 M0 基线门禁：2 通道链路预算 + 4 探针，实测 ~0.3s
    "run_oi_m0_smoke.py": 120.0,
    # 光联接模块 M1 门禁：闭式 golden + 梳齿规避规划（m 扫描）+ 4 设计点 + C13 规格锚 + 6 探针，实测 ~4.0s
    "run_oi_m1_smoke.py": 120.0,
    # 光联接模块 M2 门禁：级联/RS-only 门限口径 + 规格锚 A1–A5 + 5 设计点 + 7 探针 + 真版图接线，实测 5.77s
    "run_oi_m2_smoke.py": 120.0,
    # G-OI2 收发器真 GDS 门禁：逐规模 5 档双闸 + 布局纪律三前提两条通道 + 6 探针，实测 0.63s（冷启 ~10s）
    "run_oi_transceiver_pnr_smoke.py": 120.0,
    # 光联接模块 M2b 门禁（G-OI5 五项）：CTLE/热调/Γ 双通道/良率 erf⟷MC/封装容差 + 10 突变探针，实测 ~21s
    "run_oi_m2b_smoke.py": 120.0,
    # 光联接模块 M3 门禁（G-OI6 五项）：400G/lane TWMZM 带宽墙 + CPO 电通道闭式⟷FDTD
    # + die↔die 热/闭环热调 + mW 功耗账 + 2.5D 版图签核 + 15 突变探针，实测 ~3s
    "run_oi_m3_smoke.py": 120.0,
    "run_oi_m4_smoke.py": 120.0,
    # 光联接模块 M5 门禁（VπL 断口结算）：可行域闭式充要 + 电极/封装线双口径对拍
    # + 带宽律 1/L 证伪 1/L² + 探针 P1–P8（含 2 条「抹平断口必红」），实测 ~2s
    "run_oi_m5_smoke.py": 120.0,
    # 光子存储征程 PM-M0 门禁（材料锚库 + 单元闭式律）：33 判据 + 6 探针，实测 ~0.2s
    "run_pm_m0_smoke.py": 120.0,
    # 光子存储征程 PM-M1 门禁（JMAK + 多电平可行性律）：24 判据 + 5 探针 · 实测上界 0.3s（单测）
    "run_pm_m1_smoke.py": 120.0,
    # 光子存储征程 PM-M2 门禁（瞬态热锚 / 淬火窗口 / 临界冷却律 / drift 多源）：40 判据 + 7 探针 · 实测上界 0.3s（单测）
    "run_pm_m2_smoke.py": 120.0,
    # 光子存储征程 PM-M3 门禁（阵列版图 · 真 GDS + DRC/LVS + 独立解码）：22 判据（含 5 探针）· 实测 ~0.5s
    "run_pm_m3_smoke.py": 300.0,
    # 光子存储征程 PM-M4 门禁（外设与系统 · 读出/写驱动/系统预算/2.5D）：57 判据（含 5 探针 + v0.9.293 H1–H8 + v0.9.311 T/U + v0.9.312 V）· 实测 ~1.0s
    "run_pm_m4_smoke.py": 120.0,
    # 光子存储征程 PM-G7 结算门禁（光学域 drift 锚 → 主账口径翻转）：20 判据（含 5 探针）· 实测 <1s
    "run_pm_g7_settlement_smoke.py": 120.0,
    # 光子存储征程 PM-M5 国际对标收官门禁（规格锚逐条对拍表）：21 判据（含 6 探针）· 实测 <1s
    "run_pm_m5_smoke.py": 120.0,
    # 光子存储征程 PM-M6 门禁（相位域多电平口径 · PM-G6 结算）：33 判据（含 7 探针）· 实测 <1s
    "run_pm_m6_smoke.py": 120.0,
    # 光子存储征程 PM-G2 结算门禁（Γ 场求解标定 + 下游断口 PM-G11）：28 判据（含 8 探针）· 实测 ~23s
    "run_pm_g2_smoke.py": 300.0,
    # 光子存储阵列案例卡前端门禁（取值路径 + 反向完备 + onclick）：31 判据（含 12 探针）
    # · 实测上界 ~45s（W8 逐档子进程实跑门禁；v0.9.198 起 _GATE_SMOKE 含 M6b ⇒ 增跑
    #   run_pm_g2_smoke ~23s ⇒ 宿主耗时自 ~12s 升至 ~45s ⇒ 预算 120→180 单调放宽）
    #   🔴 v0.9.223：新纳 `run_qs_m6_smoke`（41 判据）入 `_W10_EXTRA` ⇒ 全量基线（n=20）
    #   上界升至 **63.17s** ⇒ 原 180s 仅 **2.849×**（**B9 目标棘轮红**）。按「一次给足
    #   ≈3.8~4.5×」抬到 **280s** = **4.43×**（**只抬该项耗时上限 · 绝不抬 ratchet**）。
    # 🔴 v0.9.234：PM 门禁本版新增 J2 对照面（`_W10_EXTRA` 纳
    #   `run_webui_j2_render_path_smoke.py` ⇒ 宿主须**实跑该门禁子进程**做跨源核对）
    #   ⇒ 实测上界 87.5s → **95.03s** →（v0.9.236 `_W10_EXTRA` 增纳 `run_webui_j3_render_path_smoke.py`
    #   （17.9s）+ `run_j3_ctrl_smoke.py`（17.6s）⇒ 对照面实跑更重）→ **133.1s**；
    #   原 380s 掉到 **2.855×**（**B9 目标棘轮红** · 跌破 3× 档）。
    #   按「一次给足 ≈3.8~4.5×」抬到 **520s** = **3.91×**
    #   （**只抬该项耗时上限 · 绝不抬 ratchet**）。
    # 🔴 v0.9.251（BL-M0）首轮全量 CI 当场抓出：BL 门禁（~195s，自带子进程整套体检重跑）
    #   被**误纳** `_W10_EXTRA`（`_counts10` 会实跑表内每一项）⇒ 本宿主 126s → **321.6s**，
    #   520s 掉到 **1.617×**（跌破 2× 硬闸 ⇒ B8 红）。**修法不是抬预算，而是把它移出对照面**
    #   （违反「便宜可实跑」准入准则），移出后实测回到 **~126s**。
    #   但基线按 `cross-round-max-elapsed` 聚合 ⇒ 那一次 321.6s 已永久留痕，须按 ≥3× 给足：
    #   **1000s** = 3.11×（对 321.6s 上界）· 7.9×（对移出后的真实 ~126s）。
    #   （**只抬该项耗时上限 · 绝不抬 ratchet**）
    "run_webui_pm_render_path_smoke.py": 1000.0,
    # J2 案例卡 WebUI 门禁（取值路径 + 反向完备 + **跨源一致性** + gate 机械对照）：
    #   55 判据（含 19 探针）· 实测上界 ~6s（内含 `run_j2_qpu_smoke` 子进程实跑 1 次 +
    #   3 个能力层模块 `run_selfchecks` 实跑 + λ₂ Krylov 数值对拍）⇒ 预算 300s 留足余量。
    "run_webui_j2_render_path_smoke.py": 300.0,
    # J3 测控征程 M0/M1 门禁（两锚 + 三能力层 + 测控闭环 + 跨模块口径）：21 判据（含 9 探针）
    #   · 实测上界 **12.89s**（v0.9.235 首次全量 CI 实测）⇒ 预算 300s = **23.3×**。
    #   🔴 为何必须显式登记（而不是"走默认 300s 也行"）：`run_timeout_budget_ratchet_smoke`
    #   的 **B20 覆盖反向完备**要求 `CORE_SMOKES` 每项都在本表内，否则判「盲区」必红
    #   （v0.9.235 首跑全量 CI 当场抓出：盲区 1 项 = `run_j3_ctrl_smoke.py`）。
    "run_j3_ctrl_smoke.py": 300.0,
    # J3 案例卡渲染路径门禁（v0.9.236 · J3 征程 M2+M3+M4 收官 + WebUI J3 面板）：
    #   A–G 判据（含实跑 `run_j3_ctrl_smoke` 子模块 1 次做判据数自洽 + 跨源逐值对拍）。
    #   timeout 默认 300s 留足余量（实测 ~20s）。
    "run_webui_j3_render_path_smoke.py": 300.0,
    # J4 传感系统集成征程 M0 门禁（B515 多参数解耦 + 能力层 + 跨模块同源 + 三表一致）：
    #   12 判据 · 实测上界 **~0.6s** ⇒ 预算 300s = **500×**。
    #   🔴 必须显式登记（`run_timeout_budget_ratchet_smoke` 的 B20 覆盖反向完备要求
    #   `CORE_SMOKES` 每项都在本表内，否则判「盲区」必红 —— v0.9.235/236 两次当场抓出）。
    "run_j4_multiparam_smoke.py": 300.0,
    # J4 案例卡渲染路径门禁（v0.9.237 · J4 征程 M4 收官配套）：
    #   A–G 判据（含实跑 `run_j4_multiparam_smoke` 子模块 1 次做判据数自洽 + 跨源逐值对拍）。
    #   timeout 默认 300s 留足余量（实测 ~1.2s）。
    "run_webui_j4_render_path_smoke.py": 300.0,
    #   20 判据 · 实测上界 ~1.5s（含一次 `run_j5_qnet_smoke` 子进程 ~0.9s）⇒ 给 300s 上限
    #   （与 j4 渲染门禁同档；余量充裕，不构成欠标定）。
    "run_webui_j5_render_path_smoke.py": 300.0,
    # D1 光-量异质集成面板渲染路径门禁（v0.9.261 · D1 M4）：
    #   20 判据 · 实测上界 ~1.0s（含一次 `run_v2d1_smoke` 子进程 ~0.9s）⇒ 给 300s
    #   （与 j4/j5 渲染门禁同档；余量充裕，不构成欠标定）。
    "run_webui_d1_render_path_smoke.py": 300.0,
    # J5 量子网络与接口征程 M0 门禁（B519 分发保真度 + 信道层 + 分发能力层 + 跨模块同源 + 三表一致）：
    #   20 判据 · 实测上界 **~0.7s** ⇒ 预算 300s = **≈428×**。
    #   🔴 必须显式登记（`run_timeout_budget_ratchet_smoke` 的 B20 反向完备要求
    #   `CORE_SMOKES` 每项都在本表内，否则判「盲区」必红）。
    "run_j5_qnet_smoke.py": 300.0,
    # K 征程 K0 结算审计门禁（一期未结项台账）：29 判据 · 实测上界 ~1.5s（含两次子进程调生成器）
    #   ⇒ 预算 300s = ≈200×。🔴 必须显式登记（`run_timeout_budget_ratchet_smoke` 的 B20 反向完备要求）。
    "run_k0_audit_smoke.py": 300.0,
    # K 征程 K1 协同度两口径断口结算门禁：23 判据 · 实测上界 ~0.3s（纯 math）⇒ 预算 300s = ≈1000×。
    #   🔴 必须显式登记（`run_timeout_budget_ratchet_smoke` 的 B20 反向完备要求）。
    "run_k1_cooperativity_settlement_smoke.py": 300.0,
    # K2 J1 案例卡渲染路径门禁：21 判据 · 实测上界 ~1.2s ⇒ 预算 300s = ≈250×。
    #   🔴 必须显式登记（`run_timeout_budget_ratchet_smoke` 的 B20 反向完备要求）。
    "run_webui_j1_render_path_smoke.py": 300.0,
    # K3 跨档复用常量表门禁 · 实测上界 ~1s（AST 扫描 45 模块 + 一次子进程重跑生成器）
    "run_k3_cross_stage_smoke.py": 300.0,
    # K4 覆盖矩阵门禁 · 实测上界 ~3s（子进程重跑生成器 2 次 + 独立重扫 333 门禁）
    "run_k4_coverage_smoke.py": 300.0,
    # K5 六层总览渲染门禁 · 实测上界 ~1s（读 JSON 聚合 + 3 道突变）
    "run_webui_qtrack_render_path_smoke.py": 300.0,
    # CF-M0 码族参数律门禁 · 实测 ~0.1s（纯 stdlib · GF(2) 秩 L≤6）
    "run_cf_code_family_smoke.py": 120.0,
    # D1-M0 多模换能阵列门禁 · 实测 ~0.5s（纯 math + 收敛链 5 档）
    "run_v2d1_smoke.py": 120.0,
    # D2 QEC 码族 M0 门禁（v0.9.265）：19 判据 · 实测上界 <0.5s（纯闭式+求积）
    #   ⇒ 给 120s（与 v2d1 同档；余量充裕，不构成欠标定）。
    "run_v2d2_smoke.py": 120.0,
    # D2 QEC 码族 **M1** 门禁（v0.9.266）：13 判据 · 实测上界 <0.5s（纯 stdlib + 读 index.html）
    #   ⇒ 给 120s（与 v2d1/v2d2 同档；余量充裕，不构成欠标定）。
    "run_v2d2_m1_smoke.py": 120.0,
    # 量子 foundry deck 契约层门禁（v0.9.268 · D-215）：15 判据 · 实测上界 <0.5s
    #   （纯 stdlib：字典校验 + N=5 DFT 网格跑一次 DRC）⇒ 给 120s（与 v2d1/v2d2 同档）。
    "run_quantum_deck_smoke.py": 120.0,
    "run_noise_aware_schedule_smoke.py": 120.0,   # v0.9.278 · D-226 实测 0.30s（400× 余量）
    # 超导案例卡门禁（v0.9.268 · D-216）：v0.9.301 起 **32 判据**（v0.9.299 +P 节封装 11 条 ·
    #   v0.9.301 +Q 节线路编译 6 条，`G-Db` 闭合）· 实测上界 <0.5s
    #   （闭式 + 拓扑内核度统计 + 静态扫描）⇒ 给 120s（同档；余量充裕，不构成欠标定）。
    "run_schip_case_smoke.py": 120.0,
    # CPW 准静态 + 版图反提门禁（v0.9.269 · D-217）：15 判据 · 实测上界 <0.4s
    #   （闭式椭圆积分 AGM + 版图反提 + 静态扫描，零子进程零落盘）⇒ 给 120s（同档）。
    "run_cpw_quasi_static_smoke.py": 120.0,
    # 容错编译层门禁（v0.9.270 · D-218）：16 判据 · 实测上界 <0.3s
    #   （纯 stdlib：BFS + 分层 + 整数恒等式，零 numpy 零子进程零落盘）⇒ 给 120s（同档）。
    "run_ft_compiler_smoke.py": 120.0,
    # λ/4 往返/量纲门禁（v0.9.271 · D-219）：15 判据 · 实测 <0.1s
    #   （纯 stdlib 闭式 + 往返比对，零子进程零落盘）⇒ 给 120s（同档，余量 ~1200×）。
    "run_readout_mux_units_smoke.py": 120.0,
    # 介电口径 SSOT 门禁（v0.9.272 · D-220）：19 判据 · 实测 ~2.0s
    #   （纯 stdlib，零子进程零落盘；耗时在阵列几何构建 ×3 与 solve_coupler 敏感度扫描 ×4）
    #   ⇒ 120s 预算留 61× 余量（ratchet 目标 ≥3×）。
    "run_substrate_caliber_smoke.py": 120.0,
    # 动力学电感门禁（v0.9.273 · D-221）：21 判据 · 实测 main 0.74s
    #   （纯 stdlib：双流体闭式 + BCS 复合 Simpson（u 代换去奇点）+ 极限/单调/反比判据）
    #   ⇒ 120s 预算留 160× 余量（ratchet 目标 ≥3×）。
    "run_kinetic_inductance_smoke.py": 120.0,
    # 有限导体厚度/表面阻抗门禁（v0.9.274 · D-222）：27 判据 · 实测 main 0.69s
    #   （纯 stdlib：复 k + cmath.coth + BCS σ1 的 u 代换积分（4001 点 Simpson），
    #   零子进程零落盘）⇒ 120s 预算留 173× 余量（ratchet 目标 ≥3×）。
    "run_conductor_surface_smoke.py": 120.0,
    # 公开函数可达性门禁（v0.9.275 · D-223）：16 判据 · 实测 main 4.28s
    #   （纯 ast 扫 323 个目标模块 + 1016 个语料文件，零子进程零落盘）
    #   ⇒ 120s 预算留 28× 余量（ratchet 目标 ≥3×）。
    "run_reachability_smoke.py": 120.0,
    # BL-M0 逐锚体检门禁 · 实测 ~176–210s（子进程重跑生成器 173s + 注入探针现算 + G 组）
    #   🔴 预算 900s ≈ 4.3–5.1×（跨轮上界 195s）；v0.9.252 加 G 组后实测 ~180s，未跌破 3×。
    "run_bl_anchor_guard_smoke.py": 900.0,
    # CI 门禁自身契约（棘轮时序 + 退出码契约 + cwd/模板/注释数字守卫）· 受控 fake 驱动，实测上界 <5s
    "run_ci_gate_contract_smoke.py": 120.0,
    # 光计算案例卡 WebUI 门禁（M5 收尾）· 实测上界 0.14s（单测）
    "run_pchip_case_smoke.py": 300.0,
    # 光计算征程 M2 · 实测上界 0.25s（单测）
    "run_photonic_compute_m2_smoke.py": 300.0,
    # 光计算征程 M3 · 实测上界 0.40s（单测）
    "run_photonic_compute_m3_smoke.py": 300.0,
    # 光计算征程 M4 · 实测上界 20.59s（单测）
    "run_photonic_compute_m4_smoke.py": 300.0,
    # 光计算征程 M5 · 实测上界 42.03s（单测）
    "run_photonic_compute_m5_smoke.py": 300.0,
    # 错误显示守卫 · 实测上界 0.27s（单测）
    "run_report_error_display_smoke.py": 300.0,
    # 量子传感器芯片征程 QS-M0 门禁（NV 色心磁强计基线）：自旋哈密顿量/Zeeman 闭式↔数值/
    # Ramsey 相位与对比度/灵敏度 η=δB·√T*（T/√Hz 口径）/散粒噪声闭式/V0 设计/零对比度反向探针。
    # 纯 numpy（闭式 + 数值特征值，无 scipy 泄漏），实测 <2s ⇒ 300.0s 留足余量。
    "run_qs_m0_smoke.py": 300.0,
    # QS-M1 灵敏度 FOM 体系：统一口径自检/口径反向探针/双路径一致/单调性/情景序/
    # 零对比度/零光子率/零线宽反向探针 + B474 锚接线复核。
    # 纯 numpy（无 scipy 泄漏），实测 <2s ⇒ 300.0s 留足余量。
    "run_qs_m1_smoke.py": 300.0,
    # QS-M2 退相干 + 多源噪声：回波方差 ≤ FID / DC 阶数（回波四阶、FID 二阶）/
    # CPMG 滤波函数 DC 归零 / 四源合成口径 / 单调性 / 反向探针 5 项 + B475 锚接线复核。
    # 纯 numpy（无 scipy 泄漏），实测 <2s ⇒ 300.0s 留足余量。
    "run_qs_m2_smoke.py": 300.0,
    "run_qs_m3_smoke.py": 300.0,
    "run_qs_m3b_smoke.py": 300.0,
    "run_qs_m4_smoke.py": 300.0,
    # QS-M5（v0.9.222 · G7 标定/读出闭环）：ODMR 线型/鉴别器 + 磁场闭环标度自标定 +
    # 动态范围/AC 灵敏度 + 三合一签核 + 8 反向探针 + 增锚契约（B482–B484 的
    # _GOLDEN_DISPATCH / BENCHMARK_ORDER）+ 33 项自检直连。纯 numpy（无 scipy 泄漏），
    # 实测 ~2s ⇒ 300.0s 留足余量（B20 反向完备：CORE ⊆ 超时表）。
    "run_qs_m5_smoke.py": 300.0,
    # QS-M6（v0.9.223 · G8 超导量子器件物理）：约瑟夫森 RCSJ 结 + SQUID I_c(Φ) 磁通调制
    # + 磁通-电压转导 + 磁通噪声→磁场灵敏度 + 三链签核 + 6 反向探针 + 增锚契约
    # （B485–B487 的 _GOLDEN_DISPATCH / BENCHMARK_ORDER）+ 42 项自检直连。
    # 🔴 RCSJ 积分器含 400000 步 RK4 ⇒ 本 smoke 略重于其余 QS 门禁（实测 ~2s）；
    # 纯 numpy（无 scipy 泄漏），300.0s 留足余量（B20 反向完备：CORE ⊆ 超时表）。
    "run_qs_m6_smoke.py": 300.0,
    # QS-M7（v0.9.224 · G9 超导量子传感优化）：磁通聚焦变压器有效面积 + 亚微米结噪声
    # + 优化后磁场灵敏度 + 三链签核 + 5 反向探针 + 增锚契约（B488–B490 的
    # _GOLDEN_DISPATCH / BENCHMARK_ORDER）+ 13 项自检直连。
    # 🔴 离散 Neumann 互感重建（n_seg=2048 × 2 网格）+ 4e6 MC 样本 ⇒ 本 smoke 略重
    # （实测 ~5s）；纯 numpy（无 scipy 泄漏），300.0s 留足余量（B20 反向完备：CORE ⊆ 超时表）。
    "run_qs_m7_smoke.py": 300.0,
    # QS-M8（v0.9.225 · G10 WebUI 量子传感面板）：qs_case 自检 + **跨源一致性**
    # （面板快照 ≡ qs_m0…qs_m7 现算 · 含九档 selfcheck 长度对照）+ 6 条 in-process
    # 突变探针 + 13 块反向完备 + 三入口面 + ast 零重计算断言，共 **46 判据**。
    # 🔴 本门禁**现算九档 selfcheck**（qs_m4/5/6/7 较重）⇒ 实测上界 ~21s（@10 线程），
    # 300.0s = **~14×** 留足余量（B20 反向完备：CORE ⊆ 超时表）。
    # ⚠️ **不纳** `run_webui_pm_render_path_smoke._W10_EXTRA` 对照面（~21s 会令宿主余量
    # 跌破 3× 目标档）⇒ README 顶行不声明其判据数（诚实边界 · 见 v0.9.209/211 先例）。
    "run_qs_panel_smoke.py": 300.0,
    # QS-M9（v0.9.226 · G11 多物理场量子传感整合）：五链物理 + 跨源一致性（模块 ≡ 锚核逐位）
    # + 判据 D 扫描（三锚）+ 三锚接线复核 + 6 反向探针 + 三腿对照 + 自入 CI/golden/ORDER/LAW，
    # 共 **39 判据**。纯 numpy（无 scipy 泄漏）⇒ 入 core；实测 ~0.91 s ⇒ 300.0s 留足余量
    # （B20 反向完备：CORE ⊆ 超时表）。
    "run_qs_m9_smoke.py": 300.0,
    # QS-M3c（v0.9.227 · G5 量子传感 PDK 腔几何 · 腔 QED 物理链）：三链物理 + 跨源一致性
    # （模块 ≡ 锚核逐位）+ 判据 D 扫描（三锚）+ 三锚接线复核 + 6 反向探针 + 物理整合（finesse/
    # cooperativity/Purcell/签核）+ 自入 CI/golden/ORDER/LAW + 模块自检直连（17 项），
    # 共 **31 判据**。纯标准库（无 numpy/scipy 泄漏）⇒ 入 core；实测 ~0.6 s ⇒ 300.0s 留足余量
    # （B20 反向完备：CORE ⊆ 超时表）。
    "run_qs_m3c_smoke.py": 300.0,
    # J1 量子纠错征程（QEC）· 解码器能力门禁：MWPM↔UF 对拍 + 反向探针，纯 numpy + 标准库，
    # 实测 ~0.3 s ⇒ 300.0s 留足余量（B20 反向完备：CORE ⊆ 超时表）。
    "run_j1_qec_smoke.py": 300.0,
    # J2 超导 Transmon QPU 征程（物理比特层 L2）· 物理错误模型 + J1↔J2 复利闭环门禁：闭式⇄Lindblad RK4
    # 对拍 + 频率限带 + 标定闭环 + 反向探针，纯 numpy + 标准库，实测 ~1 s ⇒ 300.0s 留足余量
    # （B20 反向完备：CORE ⊆ 超时表）。
    "run_j2_qpu_smoke.py": 300.0,
}


def _child_env() -> Dict[str, Any]:
    """子进程环境：注入线程预算（env 在进程启动时即存在 ⇒ 早于任何内核初始化，
    对 numpy/MKL/numba/torch 全部生效）。

    2026-09-05 血案：20 线程满载跑 3D FDTD 两次触发整机硬掉电（Kernel-Power 41 /
    BugcheckCode=0 + Kernel-Processor-Power 37 固件限速）。压到一半核心（上限 10）
    后实测**反而更快**（全波段 287s → 235s）且判据逐位一致。此处统一注入，使
    **所有** smoke 受益（不只是手动调用 apply_thread_budget 的那两个）。
    """
    import os as _os
    env = dict(_os.environ)
    try:
        # 线程预算 + 确定性开关（OMP_DYNAMIC/MKL_DYNAMIC=FALSE）一次落齐，
        # 与环境变量在进程启动时即存在 ⇒ 早于 torch/MKL 初始化，全部生效。
        from lda_solver.threads import thread_env_overrides
        for k, v in thread_env_overrides().items():
            env.setdefault(k, v)
    except Exception:                                  # 预算模块不可用 ⇒ 不阻断
        pass
    # 🔴 v0.9.111（2026-09-19 全面审计 §3.4）：钉死 str/bytes 哈希种子。
    # 原状下子进程 PYTHONHASHSEED 随机 ⇒ 若某处把 set 直接序列化进报告/字典，
    # 跨进程迭代顺序会漂移（现有 run_report_determinism_smoke 已兜底，此处把
    # 防线从"护栏兜底"前移到"源头消除"）。必须在子进程启动前注入方生效，
    # 故放在 env 构造处而非子进程内。
    env.setdefault("PYTHONHASHSEED", "0")
    return env


def _is_abnormal_exit(rc: int) -> bool:
    """`rc` 是否表示**被外部强行终止**（而非脚本自己 `sys.exit(非0)`）。

    🔴 必须同时认两套语义，否则这条判据在 Windows 上恒不触发：
      · POSIX：被信号杀死 ⇒ `subprocess` 给**负** rc（-9 / -15 …）；
      · Windows：`ExitProcess` 只带 32 位码，异常终止（Ctrl-C / 越界 / OOM / 栈溢出）
        表现为 **NTSTATUS**，即 `rc >= 0xC0000000`（如 0xC000013A 控制台中断、
        0xC0000005 访问违例、0xC0000017 内存不足）。
    只看 `rc < 0` 是**在 Linux 上写的判据**，在本机（win32）永远不成立 —— 这类
    「平台无关性假设」正是本项目反复踩的坑（同族：路径分隔符、换行、时钟精度）。
    """
    if rc < 0:
        return True
    return rc >= 0xC0000000


def _run_one(python: str, script: str, timeout: float) -> Dict[str, Any]:
    t0 = time.perf_counter()
    try:
        p = subprocess.run(
            [python, script], cwd=_HERE, env=_child_env(),
            capture_output=True, text=True, timeout=timeout)
        rc, out = p.returncode, (p.stdout or "") + (p.stderr or "")
        dt = time.perf_counter() - t0
        status = "PASS" if rc == 0 else "FAIL"
        tail = "\n".join(out.strip().splitlines()[-4:])
        if rc != 0:
            has_skip_line = any(_SKIP_LINE_RE.match(ln) for ln in out.splitlines())
            has_fail_evidence = bool(_FAIL_EVIDENCE_RE.search(out))
            has_env_marker = any(m in out for m in _SKIP_ENV_MARKERS)
            if has_skip_line or (has_env_marker and not has_fail_evidence):
                status = "SKIP"
            elif _is_abnormal_exit(rc):
                # 🔴 v0.9.361 血案（run_coupler_band_smoke · 2026-11-03 全量）：
                # 输出**完整**（末行 `ALL GREEN`，而这句话由 `ok` 派生，不可能与断言矛盾），
                # 但 rc≠0。`subprocess` 只在**被信号杀死**时给负 rc ⇒ 外部硬杀
                # （OOM/掉电/热保护/持续负载），**不是断言失败**。
                # 旧口径仅把「rc≠0 **且零输出**」判 CRASH ⇒「有输出、末尾被杀」落进 FAIL，
                # 等于把一次硬件抖动记成**物理判据回归** —— 本仓最危险的失真通道
                # （同族血案：v0.9.10 把漏算 3.0103dB 当成物理结论）。
                # 判据只认内核给的信号（负 rc），不猜文本。
                status = "CRASH"
                tail = (f"子进程被信号杀死（rc={rc}）—— 输出完整到末行仍为正常收尾。"
                        f"多为外部硬杀(OOM/掉电/热保护)，非断言失败；请单独重跑该 smoke 复验。")
        if status not in ("PASS", "SKIP") and not out.strip():
            # 🔴 2026-09-06 血案：run_coupler_band_smoke 在持续负载下被硬杀
            # （136s 后 rc≠0 且零输出；单独重跑 267s ALL GREEN）。Python 重定向到
            # 管道时 stdout 为块缓冲 ⇒ 被 SIGKILL/掉电干掉则缓冲全部丢失，故
            # 「非零 rc + 零输出」= 进程被外部杀死（OOM / Kernel-Power 掉电 / 热保护），
            # **不是断言失败**。若与断言 FAIL 混为一谈，后人会去"修"物理判据来
            # 对付一次硬件抖动 —— 那是本项目最危险的失真通道（参 v0.9.10 漏算
            # 3.0103dB 血案）。故单列 CRASH 状态，语义：需人工复验，不是判据错。
            status = "CRASH"
            tail = (f"子进程异常终止：rc={rc} 且零输出 —— 多为外部硬杀"
                    f"(OOM/掉电/热保护)，非断言失败。请单独重跑该 smoke 复验。")
        return {"script": script, "rc": rc, "status": status,
                "elapsed_s": round(dt, 2), "tail": tail}
    except subprocess.TimeoutExpired:
        return {"script": script, "rc": -1, "status": "TIMEOUT",
                "elapsed_s": timeout, "tail": f"超过 {timeout}s 超时"}
    except Exception as e:  # noqa: BLE001
        return {"script": script, "rc": -2, "status": "ERROR",
                "elapsed_s": round(time.perf_counter() - t0, 2),
                "tail": str(e)[:200]}


def run_ci_regression(python: Optional[str] = None, tag: str = "all",
                      timeout: float = 300.0, fail_fast: bool = False,
                      exclude: Optional[List[str]] = None,
                      timeout_override: Optional[Dict[str, float]] = None,
                      scripts: Optional[List[str]] = None,
                      resume: bool = False
                      ) -> Dict[str, Any]:
    """全量/核心回归。返回 {results, summary, acceptance, verdict}。

    timeout_override：per-script 超时覆盖（{脚本名: 秒}）——供特殊重 smoke
    单独放宽时限（如 run_ci_industrial_smoke 内部含子回归+greens 基准，
    约 300-315s 浮动，全局 300s 常顶到边界；覆盖 600s 根治偶发抖动，
    不掩盖其它 smoke 的真实超时）。

    scripts：显式脚本清单（优先级高于 tag）。供「子集契约校验」类调用
    （如 run_ci_industrial_smoke 只跑几个固定快速 smoke 验证回归入口的
    PASS/FAIL 聚合逻辑），避免整段嵌套重跑导致负载诱发抖动。清单内不存在
    的文件会被静默跳过（与 tag 分支行为一致）。
    """
    python = python or sys.executable
    if scripts is not None:
        # 显式清单优先：仅保留当前目录内真实存在的脚本
        scripts = [s for s in scripts
                   if os.path.exists(os.path.join(_HERE, s))]
    elif tag == "core":
        scripts = [s for s in CORE_SMOKES
                   if os.path.exists(os.path.join(_HERE, s))]
    elif tag == "core-fast":
        # 日常反馈档：core 减去实测重门禁（阈值见 FAST_EXCLUDE_SECONDS）。
        scripts = [s for s in CORE_FAST
                   if os.path.exists(os.path.join(_HERE, s))]
    else:
        scripts = _discover_all()
    exclude = set(exclude or [])
    scripts = [s for s in scripts if s not in exclude]
    overrides = timeout_override or {}
    if tag == "core":
        # 开跑即登记「完整 core 进行中」（F4 用；见 `_write_full_core_receipt` 的死锁说明）
        _write_full_core_receipt({"tag": tag, "n_scripts": len(scripts),
                                  "summary": {"pass": 0, "skip": 0, "fail": 0,
                                              "total_s": 0.0}}, status="running")
    if tag == "core-fast":
        # 🔴 快档必须自己说出来「我不是验收」。历史上「子集全绿当全量绿」出过 4 次事故
        # （helper_dup 红 5 版 → A1 漏 10 处 → BL 偶发 → 本地 def check）。
        _heavy = heavy_smokes()
        print("⚠️  core-fast 档：%d 道（已剔除 %d 道实测 ≥%.0fs 的重门禁）"
              % (len(scripts), len(_heavy), FAST_EXCLUDE_SECONDS), flush=True)
        print("⚠️  这一档**不是验收**：发布前必须跑 `--tag core`（%d 道）"
              % len(CORE_SMOKES), flush=True)
        print(flush=True)

    # ── 断点续跑状态（v0.9.361）───────────────────────────────────────
    _dig = code_digest()
    _csha = core_sha()
    _py = os.path.basename(python) if python else ""
    try:                                   # 解释器 identity 用「版本串 + 路径」更稳
        import subprocess as _sp
        _py = "%s|%s" % (_sp.run([python, "-V"], capture_output=True, text=True,
                                 timeout=30).stdout.strip(), python)
    except Exception:                      # noqa: BLE001
        pass
    _ck = _load_checkpoint() if resume else {}
    if not resume or _ck.get("digest") != _dig:
        # 指纹不同 ⇒ 旧记录全作废（不是「逐条比对」：指纹就差，逐条复用毫无意义）
        _ck = {"digest": _dig, "python": _py, "core_sha": _csha,
               "created_at": __import__("datetime").datetime.now()
                              .strftime("%Y-%m-%dT%H:%M:%S"), "results": {}}
    else:
        print("[resume] 续跑：代码指纹一致，复用已记录的 PASS 项", flush=True)
    _ck.setdefault("results", {})

    results: List[Dict[str, Any]] = []
    n_reused = 0
    t_total0 = time.perf_counter()
    for s in scripts:
        # run_ci_industrial_smoke 内部含子回归+greens 基准（~300-315s 浮动），
        # 内置放宽至 600s 根治偶发 TIMEOUT；其余 smoke 用全局 timeout。
        to = overrides.get(s, _BUILTIN_TIMEOUT_OVERRIDE.get(
            s, NON_CORE_TIMEOUT_OVERRIDE.get(s, timeout)))
        _ssha = _sha256_file(os.path.join(_HERE, s))
        _prev = _ck["results"].get(s) or {}
        if resume and can_reuse(_ck, _prev, digest=_dig, python=_py,
                                core_sha_=_csha, script_sha=_ssha):
            r = {"script": s, "status": "PASS", "elapsed_s": 0.0, "rc": 0,
                 "tail": "", "reused": True}
            n_reused += 1
            results.append(r)
            print(f"  [REUSE ] {s}  (上一轮已 PASS · 脚本 sha 与代码指纹均一致)",
                  flush=True)
            continue
        r = _run_one(python, s, to)
        r["script_sha"] = _ssha
        results.append(r)
        # 逐条落盘：崩溃/重启后最多丢一条（本轮的价值全在这里）
        _ck["results"][s] = {"status": r["status"], "rc": r.get("rc"),
                             "elapsed_s": r.get("elapsed_s"),
                             "script_sha": _ssha}
        _save_checkpoint(_ck)
        # 🔴 v0.9.360：**必须 flush**。此前 392 门跑 3 小时，日志文件长期 0 字节
        # （stdout 重定向是块缓冲，8KB 才吐一次）⇒ 整个回归是黑盒：看不到进度、
        # 无法判断「在跑」还是「卡死」。分档省时间，但**可观测性**不是奢侈品。
        print(f"  [{r['status']:<6}] {r['script']}  ({r['elapsed_s']}s, rc={r.get('rc')})",
              flush=True)
        # 🔴 CRASH 必须在内：新状态若漏进此元组 ⇒ 不计入失败 ⇒ 静默假绿。
        if r["status"] in _FAIL_STATUSES:
            # 故障可见性（2026-09-05 血案）：非 PASS 项必须当场打印子进程 tail，
            # 否则日志只剩一行 FAIL，排查要重跑 30 分钟全量回归才能拿到原因。
            for ln in (r.get("tail") or "(无输出)").splitlines():
                print(f"           │ {ln}")
        if fail_fast and r["status"] in _FAIL_STATUSES:
            break
    total_s = round(time.perf_counter() - t_total0, 2)

    n_pass = sum(1 for r in results if r["status"] == "PASS")
    n_skip = sum(1 for r in results if r["status"] == "SKIP")
    n_fail = sum(1 for r in results if r["status"] in _FAIL_STATUSES)
    failed = [r for r in results if r["status"] in _FAIL_STATUSES]
    skipped = [r for r in results if r["status"] == "SKIP"]
    checks = [
        {"name": f"回归通过（{n_pass}/{len(results)}，FAIL=0）",
         "ok": n_fail == 0,
         "detail": f"{n_pass} PASS / {n_skip} SKIP / {n_fail} FAIL"}
    ]
    if n_fail:
        checks.append({"name": "失败项逐条列出（可追溯）",
                       "ok": False,
                       "detail": "; ".join(f"{r['script']}(rc={r['rc']})"
                                           for r in failed[:8])})
    if n_skip:
        checks.append({"name": "SKIP 项原因透明",
                       "ok": True,
                       "detail": "; ".join(r["script"] for r in skipped[:8])})
    passed = n_fail == 0
    verdict = (f"验证合约工业化回归 {tag} 集：{n_pass} PASS / {n_skip} SKIP / "
               f"{n_fail} FAIL，总耗时 {total_s}s"
               + (f"（复用 {n_reused} 道 / 实跑 {len(results) - n_reused} 道）"
                  if n_reused else "")
               + (" —— 全绿" if passed else
                  f" —— 失败项：{'; '.join(r['script'] for r in failed[:5])}"))
    return {
        "ok": True,
        "title": f"CI 全量回归（tag={tag}）",
        "tag": tag, "python": python,
        "n_scripts": len(scripts),
        "summary": {"pass": n_pass, "skip": n_skip, "fail": n_fail,
                    "total_s": total_s, "failed": failed, "skipped": skipped,
                    "n_reused": n_reused},
        "results": results,
        "acceptance": {"checks": checks, "passed": passed},
        "verdict": verdict,
        "note": ("统一入口自动发现全部 smoke（新增零配置纳入）；SKIP=环境缺失"
                 "优雅降级（无 GPU/numba），FAIL=真失败；LLM 不进判决路径。"
                 "core 集对齐 CI 可跑（纯 numpy）；all 集含重 FDTD/GPU 项。"),
    }


# ═══════════════════════════════════════════════════════════════════════════
# 断点续跑（v0.9.361）
# ═══════════════════════════════════════════════════════════════════════════
#: checkpoint 落盘路径。**不入库**（见 `.gitignore`）：它是「这台机器跑到哪」的本机状态，
#: 入库等于把它变成可继承的声明（与 `last_full_core_green.json` 同一条纪律）。
_CI_CHECKPOINT = os.path.join(_HERE, "reports", "ci_checkpoint.json")
#: 参与「代码指纹」的**代码外**受跟踪文件 —— 它们会被门禁读（README 判据数、版本号），
#: 改它们同样能改变门禁结果，所以必须一起进指纹。文档/CHANGELOG 不进（不影响判定）。
_DIGEST_EXTRA = ("pyproject.toml", "README.md", "CONTRIBUTING.md")


def _sha256_file(path: str) -> str:
    import hashlib
    h = hashlib.sha256()
    try:
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
    except OSError:
        return ""
    return h.hexdigest()


def code_digest() -> str:
    """`lda/` 下全部 `.py` + 三份会被门禁读的根文件的**内容指纹**。

    🔴 为什么不用 git HEAD：HEAD 会把「改一句注释」也算成全新代码（续跑全失效），
    又会在「没提交但改了文件」时**漏判**（同一 HEAD 下内容已变 ⇒ 复用旧结果 = 假绿）。
    内容指纹两头都对：改了就是改了，没改就是没改。
    """
    import hashlib
    h = hashlib.sha256()
    paths = []
    for root, dirs, files in os.walk(_HERE):
        dirs[:] = sorted(d for d in dirs
                         if d not in ("__pycache__", "reports", "dist", ".pytest_cache"))
        for f in sorted(files):
            if f.endswith(".py"):
                paths.append(os.path.join(root, f))
    repo = os.path.dirname(_HERE)
    for extra in _DIGEST_EXTRA:
        q = os.path.join(repo, extra)
        if os.path.exists(q):
            paths.append(q)
    for q in paths:
        rel = os.path.relpath(q, repo).replace("\\", "/")
        h.update(rel.encode("utf-8"))
        h.update(_sha256_file(q).encode("ascii"))
    return h.hexdigest()


def core_sha() -> str:
    """`CORE_SMOKES` **顺序敏感**的指纹：道数或顺序变了，旧结果不得复用。"""
    import hashlib
    return hashlib.sha256("\n".join(CORE_SMOKES).encode("utf-8")).hexdigest()


def can_reuse(top: dict, entry: dict, *, digest: str, python: str,
              core_sha_: str, script_sha: str) -> bool:
    """**纯判定**：这条已记录的结果能不能当本次结果复用。

    六条**必须同时**成立，任何一条不满足就重跑（宁可多跑，不可假绿）：
      ① 代码指纹一致；② 解释器一致；③ `CORE_SMOKES` 指纹一致；
      ④ 原状态是 `PASS`（FAIL/SKIP/TIMEOUT 一律重跑 —— 复用失败没有意义，
         「上次红了这次也算红」不是续跑，是掩盖）；⑤ 该脚本自身 sha 一致；
      ⑥ `script_sha` 非空（读不到文件时 `_sha256_file` 返回空串，不能当「相等」）。
    """
    if not script_sha:
        return False
    return (top.get("digest") == digest
            and top.get("python") == python
            and top.get("core_sha") == core_sha_
            and entry.get("status") == "PASS"
            and entry.get("script_sha") == script_sha)


def _load_checkpoint() -> dict:
    try:
        with open(_CI_CHECKPOINT, encoding="utf-8") as fh:
            d = json.load(fh)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_checkpoint(d: dict) -> None:
    try:
        os.makedirs(os.path.dirname(_CI_CHECKPOINT), exist_ok=True)
        tmp = _CI_CHECKPOINT + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(d, fh, ensure_ascii=False, indent=1, sort_keys=True)
            fh.write("\n")
        os.replace(tmp, _CI_CHECKPOINT)      # 🔴 原子替换：半截文件不得被下次续跑读到
    except OSError as _e:                    # noqa: BLE001
        print("[warn] checkpoint 写入失败（不影响判决）：%s" % _e, file=sys.stderr)


#: 最近一次**完整 core 全绿**的凭证（v0.9.360）。
#: 🔴 为什么要有它：分档之后「日常只跑 fast」会成为常态，而发布前必须跑完整 core ——
#: 这条纪律若只写在文档里，就只是注释（本仓的标准：**没有判据的纪律 = 没有**）。
#: 凭证由 `--tag core` 全绿时自动写；`run_ci_gate_contract_smoke` 断言它的道数与当前
#: `CORE_SMOKES` 一致 ⇒ 「加了门禁却没跑过 full」这件事故会当场红。
_FULL_CORE_RECEIPT = os.path.join(_HERE, "reports", "last_full_core_green.json")


def _git_head() -> str:
    try:
        import subprocess
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=_HERE,
                              capture_output=True, text=True, timeout=20
                              ).stdout.strip()
    except Exception:                                  # noqa: BLE001
        return ""


def _write_full_core_receipt(r: Dict[str, Any], status: str = "green") -> None:
    """写「完整 core 凭证」（不含时间戳以外的易变量，便于门禁比对）。

    🔴 `status` 有两态，解决一个**死锁**：
      · `running` —— 完整 core **正在跑**（开跑时写）。此时凭证道数已是新值、但结论还没出；
      · `green`   —— 完整 core **已全绿**（跑完写）。
    没有 `running` 态，F4 就会陷入自指：第一次跑 393 门时，磁盘上的凭证还是 392 的 ⇒ F4 红
    ⇒ 整个回归必红 ⇒ **永远写不出 393 的凭证**。这不是「放宽」，而是把「本次即为完整 core」
    这个事实也记成可机核的凭证（并带 6h 陈旧上界，防崩溃后永久「进行中」）。
    """
    payload = {"tag": r.get("tag"), "n_scripts": r.get("n_scripts"),
               "pass": r["summary"]["pass"], "skip": r["summary"]["skip"],
               "fail": r["summary"]["fail"], "git_head": _git_head(),
               "total_s": r["summary"]["total_s"],
               "status": status,
               "n_reused": (r.get("summary") or {}).get("n_reused", 0),
               "core_smokes_len": len(CORE_SMOKES),
               "written_at": __import__("datetime").datetime.now()
                              .strftime("%Y-%m-%dT%H:%M:%S")}
    try:
        os.makedirs(os.path.dirname(_FULL_CORE_RECEIPT), exist_ok=True)
        with open(_FULL_CORE_RECEIPT, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2, sort_keys=True)
            f.write("\n")
        print("[receipt] 完整 core 凭证已写（%s）：%s" % (status, _FULL_CORE_RECEIPT),
              flush=True)
    except Exception as _e:                            # noqa: BLE001
        print("[warn] 凭证写入失败（不影响判决）：%s" % _e, file=sys.stderr)


def main() -> int:
    ap = argparse.ArgumentParser(description="D-77 验证合约工业化 · 全量回归")
    ap.add_argument("--tag", choices=["core", "core-fast", "all"], default="all",
                    help="core=发布前全量（≈3.3h）· core-fast=日常反馈（剔除实测 ≥30s 的重门禁）· all=全部")
    ap.add_argument("--python", default=None, help="解释器（全量推荐 venv）")
    ap.add_argument("--timeout", type=float, default=300.0)
    ap.add_argument("--fail-fast", action="store_true")
    ap.add_argument("--exclude", default="", help="逗号分隔排除脚本")
    ap.add_argument("--resume", action="store_true",
                    help="断点续跑：仅当代码指纹/解释器/CORE_SMOKES/脚本 sha 全一致时才复用"
                         "已 PASS 项；任何一处变化即重跑（宁可多跑，不可假绿）")
    ap.add_argument("--out", default=None, help="JSON 报告路径")
    a = ap.parse_args()
    excl = [x.strip() for x in a.exclude.split(",") if x.strip()]
    r = run_ci_regression(python=a.python, tag=a.tag, timeout=a.timeout,
                          fail_fast=a.fail_fast, exclude=excl, resume=a.resume)
    print(r["verdict"])
    rc = 0 if r["acceptance"]["passed"] else 1
    if a.tag == "core":
        # 🔴 v0.9.361：**失败也要写**（status="failed"）。此前只在 rc==0 时写，
        # 于是一次失败的全量会留下上一轮的 `running`，F4 在 6h 陈旧界内仍判过 ——
        # 「跑过但要红」被误当成「正在跑」。这是 F4 的漏洞，不是它的设计。
        _write_full_core_receipt(r, status="green" if rc == 0 else "failed")
    if a.out:
        try:
            _d = os.path.dirname(a.out) or "."
            os.makedirs(_d, exist_ok=True)
            with open(a.out, "w", encoding="utf-8") as f:
                json.dump(r, f, ensure_ascii=False, indent=2)
            print(f"[written] {a.out}")
        except Exception as _e:  # noqa: BLE001 —— 报告写入失败不得掩盖判决
            print(f"[warn] 报告写入失败（不影响判决 rc={rc}）：{_e}", file=sys.stderr)
    return rc


if __name__ == "__main__":
    sys.exit(main())
