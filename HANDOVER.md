# HANDOVER.md — 2026-12-06 转向交接与直接改造清单

本文档面向执行本仓库重构的会话（如 `claudeduet`）。方向判断与模块取舍已由上游统筹敲定，旧代码已在提交 `2270982` 打标签 `archive/dual-kernel-2026-10` 完整留底。**请直接按本文档执行代码清理、结构收束与最小新能力落地，不要重新发散讨论方向，也不要保留旧包袱做兼容壳。**

---

## 1. 为什么要改（历史病灶与本机实测背景）

1. **旧仓库（`2270982`）在空转**：
   - 旧定位是「双内核 3D 验证框架」：31 个 `bench/` 零件每个用 `smlibpy` 和 `build123d` 各写一遍，对照手算体积/质心真值，再加 560 行 `fuzz/` 给内核找布尔 bug。
   - 真实工程零件（如 PCB 外壳、按外部图纸建的装配体）根本没有手算体积真值，每件用两套 API 写两遍成本翻倍且被内核语义差异拖累；更关键的是 `smlibpy` 对重叠实体布尔并/交/切不可靠（F-1），旧代码甚至为了「31 件全绿」专门绕开 bug 出题。
   - 旧代码 `verify/verify.py` 与 `mcp/server.py` 里还硬编码了作者本机的 `~/CAD/smlibpy/venv` 路径，在云端和干净环境里都是脏耦合。
2. **本机真实项目已验证过的有效经验（云端环境看不到，直接吸收以下结论）**：
   - 在本机 19 件「齿轮油泵」装配建模实测中，真正救命的不是双内核比体积，而是**「拓扑门 + 规格几何门」**：曾出现开口销两条腿退化成零厚度片体、总体积却完全达标的事故，只有检查 `valid == True`、核对 `solids` 实体数与片体/壳退化才能拦住。
   - 在本机 `CampusCard`（`85.60 × 53.98 mm` ID-1 尺寸 NFC 纪念卡 PCB）等真实硬件任务中，3D 侧真正关心的是：**外形包络、安装孔位/孔径、开口位置、壁厚够不够嘉立创 FDM/SLA 打印、壳体与板子装配 `interference_mm3 == 0`**。

---

## 2. 逐目录去留与改造裁定（直接按此动手）

| 路径 | 裁定 | 具体动作 |
|---|---|---|
| `fuzz/` | **删除** | 整目录删除（历史探索已封存在 `archive/dual-kernel-2026-10` 标签）。 |
| `FINDINGS.md`、`CHANGELOG.md`、`docs/upstream-issues/` | **清理归档** | 删除顶层 `FINDINGS.md` 与 `docs/upstream-issues/`（或仅在 `docs/archive-kernel-notes.md` 留十行摘要指回 `archive/dual-kernel-2026-10`，说明放弃 `smlibpy` 主内核的 F-1 证据即可）；重写干净的 `CHANGELOG.md`。 |
| `bench/01_plate` .. `31_float_ring` | **删除** | 删除全部 31 个双内核手算题目录。改用 `tests/fixtures/` 下 2–3 个极简 `build123d` 单内核测试件（例如：单件带孔壳体、两件无干涉配合件、两件故意重叠干涉件）跑自动化单测。 |
| `verify/measure.py` | **保留并重构** | 收进正式包（建议统一为标准 `pyproject.toml` + `src/cad_tool/` 或干净的平铺包结构，提供 CLI 入口 `cad-tool` 与 `cad-mcp`）：移除 `smlibpy` 分支，专注 `build123d`（OCCT）+ `trimesh`；保留并强化实体指标（`volume_mm3`、`bbox_mm`、`bbox_min_mm`/`bbox_max_mm`、`centroid_mm`、`solids`、`faces`、`edges`、`valid`）、多实体两两干涉体积 `interference_mm3`、导出 `STEP` + `STL`（含基于 `trimesh` 的 STL 水密性 `watertight` 与最小厚度/网格合法性检查）及带隐藏线工程图 `sheet.svg` / `sheet.png`。 |
| `verify/verify.py` | **重写为规格检查器** | 删除 `check_cross`（跨内核比对）与 `~/CAD/smlibpy` 路径探测。改造为面向真实零件的**规格约束检查（`check`）**：支持声明式 JSON 规格（见下节 §3.1），不再要求填死精确到 `1e-6` 的手算体积真值。 |
| `mcp/server.py`、`mcp/worker.py`、`mcp/test_server.py` | **保留并瘦身** | 移除 `smlibpy` 双进程管理与旧 `INSTRUCTIONS` 双内核说教；保留极轻量的单内核 `build123d` 常驻会话（`run_script`、`measure`、`check_spec`、`snapshot`、`export`、`reset`），让 CC / Codex / pi 开箱即用。 |
| `.github/workflows/ci.yml` | **瘦身全绿** | 删掉 `.venv-smlib` 安装与 31 件跑分步骤；改为单 Python 3.13 环境安装 `.[dev]`（`build123d`、`trimesh`、`cairosvg`、`mcp`、`pytest`、`ruff`），跑 `ruff check`、`pytest`（含几何规格检查、工程状态日志与 MCP 端到端测试）。 |
| `README.md` | **重写** | 如实反映新定位、CLI 命令、MCP 配置与工程状态文件格式，不夸大未做功能。 |

---

## 3. 需要落地的两项核心薄能力（严控规模，不造重框架）

### 3.1 面向规格与嘉立创打印/CNC 的确定性几何检查（`cad-tool check`）

输入一份模型脚本（暴露 `result` 或 `build()`，或直接输入已导出的 `.step`/`.stl`）和一份可选的轻量规格文件 `spec.json`，输出结构化 JSON 检查报告（每项含 `id`、`status: pass|fail|warn|not_run`、`expected`、`actual`、`message`）：

1. **拓扑与可制造底线门（无需写 `spec.json` 也默认必查）**：
   - B-rep `valid == True`，`solids >= 1`（且当存在未闭合壳/零体积退化体时报错）；
   - 多实体装配（`2 <= solids <= 16`）默认测两两布尔交体积 `interference_mm3`，若未在 `spec.json` 显式允许过盈，则 `interference_mm3 > 1e-6` 直接判 `fail`；
   - 导出 STL 后用 `trimesh` 检查 `is_watertight == True`、无退化破面（嘉立创 3D 打印下单硬前置条件）。
2. **声明式规格断言（按 `spec.json` 提供的字段逐项检查，只写关心的约束）**：
   - `expected_solids`：期望实体数量（单件通常为 `1`，装配体按实数填）；
   - `bbox_mm`：支持精确值+公差（如 `{"target": [89.6, 58.0, 6.0], "tol": 0.1}`）或上下界（`min` / `max`，如限制嘉立创打印包络或外壳最大总厚）；
   - `min_wall_mm`（可选）：利用 `trimesh.ray` 在网格表面法向采样估计最小局部壁厚（例如 FDM 常用 `>= 1.2` mm、SLA `>= 0.8` mm），低于阈值报 `fail` 或 `warn`，并诚实注明是采样近似而非精确特征识别；
   - 自定义断言钩子（可选）：若模型脚本暴露 `check(shape) -> list[dict]`（用于检查特定安装孔距、PCB 留空槽无干涉等几何关系），执行并并入报告。

### 3.2 纯文本工程状态记录（`engineering-log.jsonl`，与 `partspec` 共用同一格式）

硬件项目目录（例如一个同时含 PCB 和外壳的项目）使用同一个只追加 UTF-8 JSONL 文件（默认名 `engineering-log.jsonl`），按 **1-based 行号**寻址，每行一个客观事件，**严禁写入模型总结或学习评价**。提供轻量 CLI 子命令（`cad-tool log add-decision | add-order | add-obs` 及 `cad-tool log verify`）校验行号引用完整性与文件哈希：

- **通用必填字段**：`ts`（ISO-8601 UTC/带时区时间）、`domain`（固定填 `"cad"` 或 `"pcb"`）、`kind`（`"decision"` | `"order"` | `"observation"`）。
- **三类事件最小载荷**：
  1. `kind: "decision"`（一次设计定稿或关键参数决策）：
     - `commit`（git commit 短/长哈希或 `"working-tree"`）
     - `artifacts`（产物相对路径及 SHA-256，如 `[{"path": "out/case.step", "sha256": "..."}]`）
     - `fact`（客观陈述本次定了什么几何参数/结构方案，如 `"外壳壁厚取 1.6mm，M2.5 安装柱内孔取 2.2mm 自攻"`，不写泛化经验）
     - `basis`（依据类型枚举：`"spec"` | `"datasheet_quote"` | `"calculation"` | `"simulation"` | `"measurement"` | `"model_claim_only"`）
     - `origin`（可选：`"human_proposed"` | `"agent_proposed_human_approved"`）
     - `source_ref`（可选：关联的 Agent 会话指针，如 `{"tool": "claude-code", "session_id": "...", "turns": "12-15", "excerpt_path": "..."}`）
  2. `kind: "order"`（一次嘉立创制造下单）：
     - `vendor`（默认 `"jlcpcb"`）
     - `process`（`"3dp_fdm"` | `"3dp_sla"` | `"3dp_sls"` | `"cnc"` | `"pcb_smt"` | `"pcb_bare"`）
     - `decision_line`（指向本文件前面某条 `"decision"` 事件的 1-based 行号）
     - `order_ref`（订单标识/批次名）
     - `units`（实物个体编号数组，如 `["case-v1-#1", "case-v1-#2"]`）
     - `params`（材料、层高/表面处理等客观下单参数字典）
  3. `kind: "observation"`（实物到手后的卡尺测量或装配现象）：
     - `target_line`（指向前面的 `"order"` 或 `"decision"` 事件 1-based 行号）
     - `unit`（具体哪件实物，如 `"case-v1-#1"`）
     - `measured`（客观实测键值或现象，如 `{"inner_width_mm": 54.15, "pcb_fits": true, "snap_interference": false}`）
     - `rework`（可选：对该件实物做的手工处理，如 `"锉平卡扣 0.2mm"`）
     - `evidence`（可选：照片或测量记录相对路径列表）

---

## 4. 验收标准（全部满足再提 PR）

1. 旧 `fuzz/`、31 个 `bench/` 目录、旧 `FINDINGS.md` 与所有本机硬编码路径（`~/CAD/smlibpy`）已彻底清除。
2. 标准 `pyproject.toml` 可在干净 Python 3.13 环境 `pip install -e ".[dev]"`，提供 CLI 与 MCP 入口。
3. 确定性检查器覆盖：有效实体/零片体门、多实体干涉门、STL 水密门、`spec.json` 包络/壁厚/自定义几何检查钩子。
4. `engineering-log.jsonl` 追加与校验命令可用（越界行号引用、非法 `basis`/`kind`、损坏 JSON 行均能确定性报错）。
5. `ruff check`、`pytest`（含 CLI 与 MCP 端到端测试）在本地与 `.github/workflows/ci.yml` 中全部通过。
