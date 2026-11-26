"""检索随仓库发布的初中章节题库。"""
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


def read_tsv(path):
    with path.open(encoding="utf-8-sig", newline="") as source:
        yield from csv.DictReader(source, delimiter="\t")


def tokens(value):
    return [part.strip() for part in (value or "").split("|") if part.strip()]


def query(db, args):
    conditions = ["q.stage = ?"]
    values = [args.stage]
    for column, value in (("year", args.year), ("level", args.level), ("id", args.id)):
        if value is not None:
            conditions.append(f"q.{column} = ?")
            values.append(value)
    for column, word in (("paper", args.paper), ("stem", args.word)):
        if word:
            conditions.append(f"instr(q.{column},?)>0")
            values.append(word)
    if args.audit_only or args.manual_match or args.primary_match:
        conditions.append("q.review='逐题复算'")
    if args.current:
        conditions.append("q.scope='课内候选'")
    if args.source_status:
        conditions.append("instr(q.authority,?)>0")
        values.append(args.source_status)
    if args.exclude:
        marks = ",".join("?" for _ in args.exclude)
        conditions.append(f"q.id NOT IN ({marks})")
        values.extend(args.exclude)
    if args.chapter:
        match = "EXISTS (SELECT 1 FROM match m JOIN chapter c ON m.chapter=c.id WHERE m.qid=q.id"
        if args.primary_match:
            match += """ AND m.evidence='已核课本章与题面' AND
              (m.chapter=? OR CASE WHEN instr(m.section,'|')>0 THEN substr(m.section,1,instr(m.section,'|')-1)
              ELSE m.section END=? OR instr(c.title,?)>0)"""
        else:
            match += " AND (m.chapter=? OR instr('|'||m.section||'|','|'||?||'|')>0 OR instr(c.title,?)>0)"
            if args.manual_match:
                kind = "m.evidence IN ('已核课本章与题面','已核相关章或节')"
                if args.include_cross_edition:
                    kind += " OR (m.weight>=90 AND m.evidence LIKE '知识点跨版映射：%')"
                match += f" AND ({kind})"
        conditions.append(match + ")")
        values.extend([args.chapter] * 3)
    sql = "SELECT q.* FROM question q WHERE " + " AND ".join(conditions)
    count = db.execute(f"SELECT count(*) FROM ({sql})", values).fetchone()[0]
    rows = db.execute(
        sql + " ORDER BY (q.review='逐题复算') DESC, q.year DESC,q.paper,q.id LIMIT ?",
        [*values, args.limit],
    ).fetchall()
    for row in rows:
        matches = db.execute("""
            SELECT chapter,section,evidence FROM match WHERE qid=?
            ORDER BY (chapter=? OR instr('|'||section||'|','|'||?||'|')>0) DESC, weight DESC,chapter
        """, (row["id"], args.chapter or "", args.chapter or "")).fetchall()
        locations = "|".join(tag["section"] or tag["chapter"] for tag in matches[:6])
        print(f'{row["id"]}　{row["paper"]} #{row["number"]}　{row["level"]}（{row["review"]}）'
              f'　{locations or "章待核"}　{row["authority"]}')
        print("  " + row["scope"] + "　" + row["evidence"])
        if args.chapter and matches:
            tagged = next((tag for tag in matches if args.chapter == tag["chapter"]
                           or args.chapter in tokens(tag["section"])), None)
            if tagged is not None:
                print(f'  本次匹配 {tagged["chapter"]}　{tagged["evidence"]}　主要归章 {row["primary_chapter"]}')
        print(f'  来源 {row["source"]}　原材料 {row["material"]}　题页 {row["pages"]}')
        if row["review"] == "题面冲突" and (args.show or args.teacher):
            print("  本地录文有冲突，请按校勘入口回看卷面。")
            continue
        if args.show:
            print(row["student_ready"] or row["stem"] or "请回看原卷定位。")
            if row["figures"] not in ("", "[]"):
                print(f'  图 {row["figures"]}')
        if args.teacher:
            print(row["teacher_ready"] or "\n\n".join(t for t in (row["answer"],row["solution"]) if t)
                  or f'请回看原参考答案 {row["answer_file"]}，页 {row["answer_pages"]}。')
    print(f"匹配 {count}，展示 {len(rows)} 道")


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
        parser.exit(1, str(error) + "\n")


if __name__ == "__main__":
    main()
