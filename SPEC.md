# 初中数学家长辅导规格书

## 1. Context & Goal + Non-Goals

家长提供题面、孩子原答和进度后，拿到一张可以照着问的辅导卡。教材主线为人教版 2024 审定六三制的 34 章、99 节。仓库提供本地选题、代数验算和原题题图。教学以家庭辅导为限，课堂管理、跨学段教学和个人作业档案均在范围外。

## 2. Tech Stack & Hard Constraints + Allowed/Forbidden Paths

- Python 3.9 及以上与 SQLite 支撑离线切库和检索。新编代数题由 SymPy 验算，原卷渲染使用 PyMuPDF，测试使用 pytest。
- `core/` 保存初中资源和验算引擎。`dsh-plugin/SKILL.md` 是对话指令源，两个项目级部署副本字节一致。核心脚本通过相对路径定位数据，可在两种助手之外独立运行。
- 切库和取图只读同级 `数学教学与复习/`，也接受显式源路径。输出限于新仓库。`local_records/` 保存页图和人工核对记录，`tmp/` 和 `.验收/` 用于本地暂存。
- Git 排除环境变量文件、虚拟环境、缓存、原卷 PDF、压缩包和本地记录。入库资料限于初中。待核图进入 `core/data/zhongkao_figures/pending/`，供家长核图时检索。

## 3. Data Models & API Contracts

- 教材 TSV 以 `RJ24-J01` 这样的章 ID 和 `RJ24-J05-5.2` 这样的节 ID 关联资料。覆盖表分别列出章、课节和已有真题组。
- 真题保留稳定题号、卷别、年份、原题号、来源、卷页、审核状态和题图路径。整理后的 SQLite 只保留初中章、题目和关联。答案与题面在内部索引中使用独立字段，导出给孩子的文件仅含题面和必要题图。
- 课节配对记录包括两题 ID、同一技能、难度和已授范围。首练、无提示复测及家长答案各自单独成页。[新增练习](core/data/paired_geometry/入口.md)覆盖 6 个章号，每章 2 组。
- 代数验算入口 `core/sympy_verify.py` 只输出一个 JSON 对象。`ok: true` 对应退出码 0，`ok: false` 对应退出码 1。数值使用精确字符串，区间显式提供 `left_closed` 和 `right_closed`。支持括号、明确的乘号、分数与 `sqrt(...)`。`--grade` 做年级粗筛，章节范围由技能核对。

| 模式 | 输入 | 校验结果 |
| --- | --- | --- |
| `equation` | `--eq`；二元组带 `--vars x y`，重复两次 `--eq` | 解的状态、实数解、逐式回代差值、超纲原因 |
| `rational` | `--expr` 或 `--eq` | 原定义域、分母禁值、化简式或去分母后的有效解、增根和回代 |
| `inequality` | 一次或多次 `--rel` | 每条和交集的区间、开闭端点、整数解与数量。无界或超过 2000 个时省略清单 |
| `factor` | `--expr` 加 `--candidate`，可带 `--vars x y` | 整式等价性、有理系数范围内的分解完整性 |
| `quadratic` | `--expr`，可带 `--interval=左端点,右端点` | 对称轴、顶点、开口、轴交点和指定闭区间最值 |
- 缺图清单以稳定题号关联卷页和题干。完整卷页和人工核对记录保存在本地。随仓库保留 36 道题的[渲染索引](core/data/zhongkao_figures/渲染索引.tsv)和待核裁图。

## 4. Core Logic & Edge Cases

1. 先确认原答和已学进度，模糊字迹列出待确认的字或式子。
2. 用四块辅导卡定位最早出错的一步，再给三句渐进问话、一道无提示巩固题和折叠答案。第一问后仍卡住时，换更简单的同类小例，再回原题。
3. 用精确代数和题目原定义域复核新编题。原图未核对、题面不全或已学方法覆盖不了时，换一道条件完整的原题。
4. 收回独立作答后才判断是否过关。家长要求记录时，只在本地保存下一次辅导需要的简要信息。

## 5. Execution Tasks Checklist

- [x] P0 切出 34 章、99 节和中考练习，核对两处技能部署。
- [x] P1 验证代数五种模式及易错边界。
- [x] P2 渲染原卷定位页、标记待核裁图、补齐跨年份配对。
- [x] P3 验证链接、题面隔离、测试和 Git 文件体积。

## 6. Acceptance Criteria & Verification Commands

在项目根目录运行以下命令。

```bash
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -r requirements.txt
python3 scripts/slice_junior_from_source.py
python3 -m pytest tests/test_sympy_verify.py -q
python3 scripts/render_missing_zhongkao_pages.py
python3 scripts/verify_junior.py --strict
git status --short
```

切库和渲染使用本地源目录，两条维护命令接受 `--source`。已有源裁切和渲染索引随仓库发布，普通验收可单独运行。渲染生成的整页图供人工复核。仓库验收涵盖两端技能、教材规模、真题检索、链接、题面隔离、依赖测试和 Git 候选文件。体积按候选文件的原始字节数统计，目标低于 30 MB。
