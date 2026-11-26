"""从只读教学资料中提取初中主线与可在本地查询的中考题。"""

import argparse
import ast
from contextlib import closing
import csv
from io import StringIO
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
from tempfile import TemporaryDirectory
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
SOURCE_SKILL = Path(".agents/skills/math-teaching-review")
LIBRARY = Path("资料库")
PREP = LIBRARY / "课节备课"
SUMMARY = LIBRARY / "教材章节归纳"
BANK = LIBRARY / "初中数学题库"
EXAM = LIBRARY / "外部题库/中考真题"
INDEX = LIBRARY / "教材章节题库/更新版"
PAIR = INDEX / "课节真题训练"
REFERENCES = SOURCE_SKILL / "references"
CURRICULUM = REFERENCES / "教材章节/初中"
EXAMPLES = Path("验收样例/学生可读性")
DB_FILE = INDEX / "章节题库.sqlite3"
FIGURE_TODO = Path("data/missing_figures_todo.md")
EDITION = "人教版2024审定（六三）"
FORBIDDEN_DIRS = {".验收", ".git", "__pycache__", ".venv", "data_heavy", "logs", "local_records", "tmp"}
FORBIDDEN_STAGE = re.compile(r"高中|高考|小学|人教[\s_-]*[ABabＡＢａｂ](?:版|[-_.]|$)|^H-[A-Z]|选择性必修")
ALLOWED_SUFFIXES = {".md", ".png", ".jpg", ".jpeg", ".webp", ".svg", ".tsv", ".csv", ".jsonl", ".json", ".txt"}
MARKDOWN_LINK = re.compile(r"(?P<image>!?)\[(?P<label>[^\[\]\n]+)\]\((?P<target><[^>\n]+>|(?:[^()\r\n]|\([^()\r\n]*\))*)\)")
ANCHOR = re.compile(r"<a\s+(?:id|name)=[\"']([^\"']+)[\"']|\{#([^}]+)\}")
CHOICE_LABELS = ("学生题.md", "学生练习.md", "首练.md", "换题复测.md", "无提示复测.md",
                 "学生复测.md", "学生独立复测.md", "教师整章取用演练-无提示复测.md",
                 "教师整章取用演练-学生页.md", "初中人教六三制-学生题.md")


def forbidden(path):
    return (path.name.casefold() == ".env" or path.name.casefold().startswith(".env.")
            or path.suffix.casefold() in {".pdf", ".zip"}
            or any(part in FORBIDDEN_DIRS or FORBIDDEN_STAGE.search(part) for part in path.parts))


def source_dir(provided=None):
    if provided is None:
        candidates = (ROOT.parent / "数学教学与复习", ROOT.parent / "数学/数学教学与复习")
        provided = next((path for path in candidates if (path / PREP / "初中").is_dir()), None)
        if provided is None:
            raise ValueError("找不到初中源目录：" + "、".join(map(str, candidates)))
    path = provided.resolve(strict=True)
    if path == ROOT or path.is_relative_to(ROOT) or ROOT.is_relative_to(path):
        raise ValueError("源目录与输出仓库必须分开")
    return path


def destination(relative):
    return relative.relative_to(SOURCE_SKILL) if relative.is_relative_to(SOURCE_SKILL) else relative


def read_tsv(path):
    with path.open(encoding="utf-8-sig", newline="") as handle:
        yield from csv.DictReader(handle, delimiter="\t")


def junior_table(path, *, mainline=True):
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle, delimiter="\t")
        output = StringIO()
        writer = csv.DictWriter(output, fieldnames=reader.fieldnames, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(row for row in reader
                         if row["学段"] == "初中" and (not mainline or row["版本"] == EDITION))
    return output.getvalue()


def markdown_destination(target):
    return target.strip().strip("<>").split(' "', 1)[0].split(" '", 1)[0]


def markdown_section(body, heading):
    return re.search(rf"(?ms)^## {re.escape(heading)}\n.*?(?=^## |\Z)", body).group().rstrip()


def material_rows(body):
    """识别原清单跨行的页码单元格，保留页号顺序。"""
    for item in re.finditer(r"(?ms)^\|\s*(zk-[\w-]+)\s*\|([^|]+)\|([^|]+)\|([^|]+)\|([^|]+)\|([^|]+)\|", body):
        qid, paper, chapter, level, source, pages = (part.strip() for part in item.groups())
        yield qid, paper, chapter, level, source, "、".join(re.findall(r"\d+", pages)) or pages


def figure_list(body):
    rows = list(material_rows(body))
    if len({item[0] for item in rows}) != 36:
        raise ValueError(f"缺图清单应有 36 个不同题号，实际读到 {len(rows)} 条")
    lines = [
        "# 发题前取图",
        "",
        "这些中考题需要原卷中的图、选项或补充材料。核对完整题面以后才能发给孩子。",
        "页码指原文件的 PDF 页序。下面的路径用于回查原库卷面。",
        "",
        "| 题号 | 卷名和题号 | 主章 | 层级 | 原库卷面 | 页码 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    return "\n".join(lines + ["| " + " | ".join(row) + " |" for row in rows]) + "\n"


def select(source):
    trees = (
        PREP / "初中", SUMMARY / "初中", BANK / "分层练习", EXAM / "题图", CURRICULUM,
        EXAMPLES / "初中", EXAMPLES / "几何", Path("验收样例/按课本备课/初中"),
    )
    files = {
        BANK / "入口.md", BANK / "发题前取图.md",
        SUMMARY / "章诊断/初中人教六三制-学生题.md",
        SUMMARY / "章诊断/初中人教六三制-教师页.md",
        INDEX / "初中真题章索引.tsv", INDEX / "初中章题导航.md",
        *(EXAM / name for name in ("题目.jsonl", "原卷题目.jsonl", "定位补录.jsonl",
                                  "原卷来源与校验.json", "公开试卷候选索引.csv")),
    }
    missing = [str(path) for path in (*trees, PAIR) if not (source / path).is_dir()]
    for path in (*trees, PAIR):
        if not (source / path).is_dir():
            continue
        for item in (source / path).rglob("*"):
            relative = item.relative_to(source)
            if path == PAIR and not relative.relative_to(PAIR).parts[0].startswith("J-"):
                continue
            if item.is_file() and item.suffix.lower() in ALLOWED_SUFFIXES and not forbidden(relative):
                files.add(relative)
    files.discard(SUMMARY / "初中/初中结课过渡课.md")
    transformed = {
        PREP / "覆盖清单.tsv", SUMMARY / "章题覆盖.tsv", SUMMARY / "逐章真题覆盖与缺项.md",
        PAIR / "主线课节真题训练覆盖.tsv", PAIR / "课节真题训练入口.md",
        EXAMPLES / "总览.md", REFERENCES / "知识地图.md", REFERENCES / "覆盖清单.md", DB_FILE,
        *(SOURCE_SKILL / "scripts" / name for name in ("章节真题.py", "课节真题训练.py", "中考训练.py")),
    }
    missing.extend(str(path) for path in files | transformed if not (source / path).is_file())
    if missing:
        raise ValueError("原库未命中路径：\n" + "\n".join(sorted(missing)))
    for path in files | transformed:
        item = source / path
        if item.resolve(strict=True) != item or item.is_symlink():
            raise ValueError(f"拒绝从符号链接读取：{path}")
    return files | transformed


def slice_database(original, output):
    """重新创建单学段数据库。源连接禁止写入及创建日志文件。"""
    uri = original.as_uri() + "?mode=ro&immutable=1"
    with closing(sqlite3.connect(uri, uri=True)) as source, closing(sqlite3.connect(output)) as target, target:
        queries = {
            "chapter": "SELECT * FROM chapter WHERE stage='初中'",
            "question": "SELECT * FROM question WHERE stage='初中'",
            "match": """SELECT m.* FROM match m JOIN question q ON q.id=m.qid
                        JOIN chapter c ON c.id=m.chapter WHERE q.stage='初中' AND c.stage='初中'""",
        }
        for table, query in queries.items():
            schema = source.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()
            if schema is None:
                raise ValueError(f"源索引缺表：{table}")
            target.execute(schema[0])
            cursor = source.execute(query)
            placeholders = ",".join("?" for _ in cursor.description)
            target.executemany(f"INSERT INTO {table} VALUES ({placeholders})", cursor)
        target.executescript("""
            CREATE INDEX by_chapter ON match (chapter, section, qid);
            CREATE INDEX by_stage ON question (stage, year, level);
        """)


def sections_used(path, *names):
    body = path.read_text(encoding="utf-8")
    found = {node.name: ast.get_source_segment(body, node) for node in ast.parse(body).body
             if isinstance(node, ast.FunctionDef) and node.name in names}
    return "\n\n\n".join(found[name] for name in names)


def adapt_script(path):
    if path.stem == "章节真题":
        return """\"\"\"检索随仓库发布的初中章节题库。\"\"\"
import argparse
from contextlib import closing
import csv
from pathlib import Path
import sqlite3

PROJECT = Path(__file__).resolve().parents[1]
REFERENCES = PROJECT / "references/教材章节"
LEVELS = ("L1", "L2", "L3", "L4", "待核")


def index_location(project):
    return Path("资料库/教材章节题库/更新版")


""" + sections_used(path, "read_tsv", "tokens", "query") + """


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=PROJECT)
    parser.add_argument("--index", type=Path)
    search = parser.add_subparsers(dest="command", required=True).add_parser("search")
    search.add_argument("--stage", choices=("初中",), default="初中")
    search.add_argument("--chapter")
    search.add_argument("--year", type=int)
    search.add_argument("--paper")
    search.add_argument("--word")
    search.add_argument("--id")
    search.add_argument("--level", choices=LEVELS)
    search.add_argument("--limit", type=int, default=10)
    search.add_argument("--audit-only", action="store_true")
    matching = search.add_mutually_exclusive_group()
    matching.add_argument("--manual-match", action="store_true")
    matching.add_argument("--primary-match", action="store_true")
    search.add_argument("--include-cross-edition", action="store_true")
    search.add_argument("--current", action="store_true")
    search.add_argument("--source-status")
    search.add_argument("--exclude", action="append", default=[])
    search.add_argument("--show", action="store_true", help="展示题面")
    search.add_argument("--teacher", action="store_true", help="展示家长参考解答")
    args = parser.parse_args()
    if args.limit < 1:
        parser.error("数量须为正")
    if (args.manual_match or args.primary_match) and not args.chapter:
        parser.error("人工匹配需要指定章节")
    if args.include_cross_edition and not args.manual_match:
        parser.error("--include-cross-edition 需要配合 --manual-match")
    target = args.root / (args.index or index_location(args.root)) / "章节题库.sqlite3"
    try:
        with closing(sqlite3.connect(target.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            query(db, args)
    except sqlite3.Error as error:
        parser.exit(1, str(error) + "\\n")


if __name__ == "__main__":
    main()
"""
    if path.stem == "课节真题训练":
        original = path.read_text(encoding="utf-8")
        markers = original[original.index("EXTERNAL_FIGURE ="):original.index("def read_questions")]
        return """\"\"\"检索已核对的初中课节真题首练与复测。\"\"\"
import argparse
from contextlib import closing
from pathlib import Path
import re
import sqlite3

from 章节真题 import PROJECT, LEVELS, index_location, read_tsv

PACK = "课节真题训练"
""" + markers + """def approved_figure_path(project, stage, name):
    directory = project / "资料库/外部题库/中考真题/题图"
    path = (project / name).resolve()
    if (stage == "初中" and path.is_relative_to(directory.resolve())
            and path.suffix.lower() == ".png" and path.is_file()):
        return path
    return None


""" + sections_used(path, "read_questions", "paper") + """


def load_pairs(project, index=None):
    path = project / "references/教材章节/初中/首练复测.tsv"
    folder = project / (index or index_location(project)) / PACK
    questions = read_questions(project, index)
    seen = set()
    for pair in read_tsv(path):
        identifier = pair["pair_id"]
        first, retest = (questions[pair[key]] for key in ("first_id", "retest_id"))
        if (identifier in seen or first["year"] == retest["year"] or first["id"] == retest["id"]
                or not all(row["stage"] == "初中" and row["level"] == pair["level"] for row in (first, retest))
                or not all((folder / identifier / page).is_file()
                           for page in ("首练.md", "换题复测.md", "教师答案.md"))):
            raise ValueError(f"{identifier} 的年份、难度或独立文件校验失败")
        seen.add(identifier)
        yield pair, first, retest, folder / identifier


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("find", "check"))
    parser.add_argument("--root", type=Path, default=PROJECT)
    parser.add_argument("--index", type=Path)
    parser.add_argument("--section")
    parser.add_argument("--level", choices=LEVELS[:-1])
    parser.add_argument("--exclude", action="append", default=[])
    args = parser.parse_args()
    if args.action == "find" and not args.section:
        parser.error("find 需要 --section")
    try:
        pairs = list(load_pairs(args.root.resolve(), args.index))
        if args.action == "check":
            print(f"初中已核对真题组 {len(pairs)} 组")
            return
        for pair, first, retest, folder in pairs:
            lesson = pair["section_id"]
            if args.section not in (lesson, lesson.rsplit("-", 1)[0]):
                continue
            if args.level and args.level != pair["level"]:
                continue
            if {first["id"], retest["id"]}.intersection(args.exclude):
                continue
            print(f'{pair["pair_id"]}　{pair["level"]}　{pair["skill"]}　{paper(first)} → {paper(retest)}')
            print(folder)
    except (OSError, ValueError, sqlite3.Error, KeyError) as error:
        parser.exit(1, str(error) + "\\n")


if __name__ == "__main__":
    main()
"""
    original = path.read_text(encoding="utf-8")
    main = original[original.index("def main():"):]
    main = re.sub(r'^    layers = .*\n    layers.add_argument.*\n', "", main, flags=re.M)
    main = re.sub(r'^        if args.action == "publish-layers":\n.*\n.*\n', "", main, flags=re.M)
    main = main.replace('export_pack(chosen[:args.limit], args.output, "按章分层课堂练习", exam="中考")',
                        'export_pack(chosen[:args.limit], args.output)')
    return """\"\"\"选取已复算的中考题，按需导出独立题面和家长答案。\"\"\"
import argparse
from contextlib import closing
import json
from pathlib import Path
from shutil import copyfile
import sqlite3
from tempfile import TemporaryDirectory

from 章节真题 import PROJECT, LEVELS, index_location
from 课节真题训练 import ANSWER_MARKER, EXTERNAL_FIGURE, SOURCE_LINK, approved_figure_path


def positive(value):
    count = int(value)
    if count < 1:
        raise argparse.ArgumentTypeError("数量必须大于 0")
    return count


def paper_title(row):
    return f'{row["paper"]}第 {row["number"]} 题'


def export_pack(rows, folder):
    if folder.exists():
        raise ValueError(f"目标文件夹已存在：{folder}")
    folder.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=folder.parent) as temp:
        staged = Path(temp) / "题单"
        staged.mkdir()
        stems, answers, sources = ["# 中考数学练习"], ["# 家长核对区"], ["# 题源"]
        for i, row in enumerate(rows, 1):
            title = f"## 第 {i} 题"
            stems.extend((title, row["stem"]))
            answers.extend((title, row["key"]))
            sources.append(f'- {i}. {paper_title(row)} · `{row["id"]}` · {row["source"]}')
            for j, name in enumerate(row["student_figures"], 1):
                source = approved_figure_path(PROJECT, "初中", name)
                if source is None:
                    raise ValueError(f'{row["id"]} 缺已核学生题图')
                image = Path(f"题图/第{i}题-{j}.png")
                (staged / image).parent.mkdir(exist_ok=True)
                copyfile(source, staged / image)
                stems.append(f"![题图]({image.as_posix()})")
        for name, parts in (("学生题.md", stems), ("教师答案.md", answers), ("选题记录.md", sources)):
            (staged / name).write_text("\\n\\n".join(parts) + "\\n", encoding="utf-8")
        staged.rename(folder)


""" + sections_used(path, "read_bank") + "\n\n\n" + main


def generated_navigation():
    return {
        Path("课本章节与真题.md"): """# 按课本找初中题

使用人教版 2024 审定六三制，先确定孩子已经学过的册、章和节。

- [教材册章](资料库/教材章节归纳/入口.md) · [逐章真题覆盖](资料库/教材章节归纳/逐章真题覆盖与缺项.md)
- [主线课节路径](资料库/课节备课/课节备课入口.md) · [知识地图](references/知识地图.md)
- [中考练习](资料库/初中数学题库/入口.md) · [现有真题首练和复测](资料库/教材章节题库/更新版/课节真题训练/课节真题训练入口.md)
""",
        SUMMARY / "入口.md": """# 初中教材章节归纳

- [六册归纳](初中/初中章节归纳.md) · [章际联系](初中/初中章际联系.tsv)
- [逐章真题覆盖与缺项](逐章真题覆盖与缺项.md) · [章题覆盖 TSV](章题覆盖.tsv)
- [各章诊断题](章诊断/初中人教六三制-学生题.md) · [家长参考答案](章诊断/初中人教六三制-教师页.md)
""",
        PREP / "课节备课入口.md": """# 人教版 2024 六三制初中课节包

教材主线有 34 章、99 节。根据[课节清单](覆盖清单.tsv)中的册次、章 ID 和节 ID，进入本目录下的 `初中/册次/章 ID/节 ID/`。
每节提供讲解、练习、答案和独立复测，按孩子实际学过的方法取用。

- [教材目录与版本](../../references/教材章节/初中/教材目录与版本.md)
- [各章归纳](../教材章节归纳/入口.md)
- [逐节真题配对覆盖](../教材章节题库/更新版/课节真题训练/主线课节真题训练覆盖.tsv)
""",
    }


def markdown_content(relative, body):
    if relative == BANK / "发题前取图.md":
        return figure_list(body)
    if relative == EXAMPLES / "总览.md":
        body = body.replace("4 组、7 份模拟学生原答", "两组初中模拟作答")
        return "\n".join(line for line in body.splitlines() if not FORBIDDEN_STAGE.search(line)) + "\n"
    if relative in {REFERENCES / "知识地图.md", REFERENCES / "覆盖清单.md"}:
        return "# 初中" + relative.stem + "\n\n" + markdown_section(body, "初中") + "\n"
    if relative == SUMMARY / "逐章真题覆盖与缺项.md":
        return "# 初中逐章真题覆盖与缺项\n\n[章归纳入口](入口.md) · [章题覆盖 TSV](章题覆盖.tsv)\n\n" + (
            body[body.index("## 人教版2024"):body.index("## 人教A")].rstrip() + "\n"
        )
    if relative == PAIR / "课节真题训练入口.md":
        return "# 初中课节真题首练与换题复测\n\n[主线课节覆盖表](主线课节真题训练覆盖.tsv)\n\n" + (
            markdown_section(body, "初中") + "\n"
        )
    if relative == BANK / "入口.md":
        body = re.sub(r"。另有 [^\n]+几何样本[^\n]+", "。", body)
        body = re.sub(r" · \[历年中考卷面归档\].*", "", body)
        body = re.sub(r"\[下载中考四层题单 ZIP\][^·]+· ", "", body)
        body = re.sub(r"```powershell\n.*?\n```", (
            "```bash\npython3 core/scripts/中考训练.py list --chapter RJ24-J05-5.1\n"
            "python3 core/scripts/中考训练.py pack --chapter RJ24-J14 --limit 1 --output local_records/三角形\n```"
        ), body, flags=re.S)
    if "复测" in relative.name and relative.name != "课节真题训练入口.md":
        body = re.sub(r"^# [^\n]+", "# 独立复测", body, count=1, flags=re.M)
    return body


def rewrite_links(body, source_relative, selected, source, unresolved):
    target_relative = destination(source_relative)

    def rewrite(match):
        label = match["label"]
        raw = markdown_destination(match["target"])
        url = urlsplit(raw)
        if url.scheme or url.netloc or not url.path:
            return match[0]
        linked = Path(os.path.normpath(source_relative.parent / unquote(url.path)))
        if linked in selected:
            updated = Path(os.path.relpath(destination(linked), target_relative.parent)).as_posix()
            if updated == unquote(url.path):
                return match[0]
            suffix = f"#{url.fragment}" if url.fragment else ""
            return f'{match["image"]}[{label}]({updated}{suffix})'
        absent = not (source / linked).exists()
        unresolved[("原库路径不存在" if absent else "范围外引用", linked.as_posix())].add(source_relative.as_posix())
        return f"`{label}`（原库资料）"

    return MARKDOWN_LINK.sub(rewrite, body)


def slice_source(source, output):
    from collections import defaultdict

    selected = select(source)
    navigation = generated_navigation()
    all_paths = selected | navigation.keys()
    unresolved = defaultdict(set)
    mixed_tables = {PREP / "覆盖清单.tsv", SUMMARY / "章题覆盖.tsv", PAIR / "主线课节真题训练覆盖.tsv"}
    for relative in sorted(selected):
        original = source / relative
        target = output / destination(relative)
        target.parent.mkdir(parents=True, exist_ok=True)
        if relative == DB_FILE:
            slice_database(original, target)
        elif relative in mixed_tables:
            target.write_text(junior_table(original), encoding="utf-8")
        elif relative.suffix == ".py":
            target.write_text(adapt_script(original), encoding="utf-8")
        elif relative.suffix == ".md":
            body = markdown_content(relative, original.read_text(encoding="utf-8-sig"))
            body = rewrite_links(body, relative, all_paths, source, unresolved)
            target.write_text(body, encoding="utf-8")
        else:
            shutil.copyfile(original, target)
    for relative, body in navigation.items():
        (output / relative).write_text(body, encoding="utf-8")
    (output / FIGURE_TODO).parent.mkdir(exist_ok=True)
    shutil.copyfile(output / BANK / "发题前取图.md", output / FIGURE_TODO)
    return selected, unresolved


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, help="教学与复习源目录，默认查找同级目录")
    args = parser.parse_args()
    try:
        source = source_dir(args.source)
        core = ROOT / "core"
        scratch = ROOT / "tmp"
        records = ROOT / ".验收"
        for folder in (core, scratch, records):
            if folder.is_symlink():
                raise ValueError(f"输出目录不能是符号链接：{folder}")
            folder.mkdir(exist_ok=True)
        with TemporaryDirectory(prefix="slice-", dir=scratch) as temp:
            staging = Path(temp)
            selected, unresolved = slice_source(source, staging)
            files = sorted(path.relative_to(staging) for path in staging.rglob("*") if path.is_file())
            for path in files:
                target = core / path
                if target.resolve() != target or target.is_symlink():
                    raise ValueError(f"输出路径含符号链接：{target}")
            total = sum((staging / path).stat().st_size for path in files)
            for path in files:
                target = core / path
                target.parent.mkdir(parents=True, exist_ok=True)
                (staging / path).replace(target)
        details = {
            "source_files": len(selected), "files": len(files), "bytes": total,
            "references": [{"status": status, "path": path, "documents": sorted(documents)}
                           for (status, path), documents in sorted(unresolved.items())],
        }
        (records / "slice.json").write_text(json.dumps(details, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"命中原库 {len(selected)} 个文件，输出 {len(files)} 个初中文件，{total / 1_000_000:.2f} MB")
        for row in details["references"]:
            if row["status"] == "原库路径不存在":
                print(f'原库链接未命中：{row["path"]}')
    except (OSError, ValueError, KeyError, sqlite3.Error, AttributeError) as error:
        parser.exit(1, f"切库失败：{error}\n")


if __name__ == "__main__":
    main()
