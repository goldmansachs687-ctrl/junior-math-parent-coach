"""选取已复算的中考题，按需导出独立题面和家长答案。"""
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
            (staged / name).write_text("\n\n".join(parts) + "\n", encoding="utf-8")
        staged.rename(folder)


def read_bank(index, chapter=None, level=None, year=None, excluded=(), *, include_related=False):
    params = []
    sql = ("SELECT q.* FROM question q WHERE q.stage='初中' AND q.review='逐题复算' "
           "AND q.student_ready!='' AND q.teacher_ready!=''")
    with closing(sqlite3.connect((index / "章节题库.sqlite3").resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        if chapter:
            if not db.execute("SELECT 1 FROM chapter WHERE id=? AND stage='初中'", (chapter,)).fetchone():
                raise ValueError(f"没有这个初中主线章或课节 ID：{chapter}")
            evidence = "m.evidence='已核课本章与题面'"
            section = "CASE WHEN instr(m.section,'|')>0 THEN substr(m.section,1,instr(m.section,'|')-1) ELSE m.section END=?"
            cross = "m.weight>=90 AND m.evidence LIKE '知识点跨版映射：RJ24-%'"
            mapped_section = "instr('|'||m.section||'|','|'||?||'|')>0"
            if include_related:
                evidence = "m.evidence IN ('已核课本章与题面','已核相关章或节')"
                section = mapped_section
            else:
                cross += " AND m.evidence='知识点跨版映射：'||q.primary_chapter"
            sql += f""" AND EXISTS (SELECT 1 FROM match m WHERE m.qid=q.id
                       AND (({evidence} AND (m.chapter=? OR ({section})))
                         OR ({cross} AND (m.chapter=? OR ({mapped_section})))))"""
            params.extend((chapter,) * 4)
        if level:
            sql += " AND q.level=?"
            params.append(level)
        if year:
            sql += " AND q.year=?"
            params.append(year)
        rows = db.execute(sql + " ORDER BY year DESC,paper,id", params).fetchall()
    chosen, needs_figure = [], []
    excluded = set(excluded)
    for row in rows:
        if row["id"] in excluded:
            continue
        figures = json.loads(row["figures"] or "[]")
        portable = [path for path in figures if approved_figure_path(PROJECT, "初中", path)]
        stem = row["student_ready"]
        if ANSWER_MARKER.search(stem):
            raise ValueError(f'{row["id"]} 的学生页含教师标签')
        record = dict(id=row["id"], paper=row["paper"], number=row["number"], section=row["section"],
                      level=row["level"], year=row["year"], skill=row["primary_chapter"], curriculum="中考章关联",
                      stem=stem, key=row["teacher_ready"], source=row["source"], source_pdf=row["material"],
                      question_pages=row["pages"], student_figures=portable)
        if len(figures) != len(portable) or SOURCE_LINK.search(stem) or not portable and EXTERNAL_FIGURE.search(stem):
            needs_figure.append(record)
        else:
            chosen.append(record)
    return chosen, needs_figure


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--index", type=Path, help="指定独立章题索引目录")
    commands = parser.add_subparsers(dest="action", required=True)
    for action in ("list", "pack"):
        sub = commands.add_parser(action)
        sub.add_argument("--chapter", help="初中教材章或课节 ID")
        sub.add_argument("--include-related", action="store_true", help="同时纳入含本章技能的已核综合题")
        sub.add_argument("--level", choices=LEVELS)
        sub.add_argument("--year", type=int)
        sub.add_argument("--exclude", action="append", default=[])
        sub.add_argument("--limit", type=positive, default=10)
        if action == "pack":
            sub.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    index = PROJECT / (args.index or index_location(PROJECT))
    try:
        if args.include_related and not args.chapter:
            raise ValueError("--include-related 需要配合 --chapter")
        chosen, needs_figure = read_bank(index, args.chapter, args.level, args.year, args.exclude,
                                         include_related=args.include_related)
        if args.action == "pack":
            if not chosen:
                raise ValueError(f"没有可直接发的题。匹配但需先补题图或卷面材料的已核题为 {len(needs_figure)} 道。")
            export_pack(chosen[:args.limit], args.output)
        print(f"可独立发 {len(chosen)} 道，发题前取图或补卷面材料 {len(needs_figure)} 道。")
        for row in chosen[:args.limit]:
            print(row["id"], row["level"], row["skill"], paper_title(row))
        if args.action == "list":
            for row in needs_figure[:args.limit]:
                print("取图", row["id"], row["level"], row["source_pdf"], row["question_pages"])
    except (OSError, ValueError, sqlite3.Error) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
