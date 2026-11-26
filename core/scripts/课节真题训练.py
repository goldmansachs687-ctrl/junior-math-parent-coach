"""检索已核对的初中课节真题首练与复测。"""
import argparse
from contextlib import closing
from pathlib import Path
import re
import sqlite3

from 章节真题 import PROJECT, LEVELS, index_location, read_tsv

PACK = "课节真题训练"
EXTERNAL_FIGURE = re.compile(
    r"如(?:下|右|左|原卷(?:第\s*\d+\s*题)?)?图|见(?:原卷|题图|图)|图见|须配图|需配图|"
    r"参见原卷|见示意图|按原卷(?:图|选项)|从原卷选项|"
    r"须[^。；\n]{0,12}(?:题图|原图|图表|卷面|第[^。；\n]{0,8}页)|必须同时显示卷面"
)
SOURCE_LINK = re.compile(r"\[(?:本地卷面|原卷|原题|题图|查看图|图形)[^\]\n]*\]\(")
OPTION_MARKER = re.compile(r"(?<!\w)([A-D])[．.、]\s*")
ANSWER_MARKER = re.compile(r"(?m)^\s*(?:#+\s+)?(?:参考答案|答案|解析|教师用|教师评分)(?:\s*[:：]|\s*$)")


def approved_figure_path(project, stage, name):
    directory = project / "资料库/外部题库/中考真题/题图"
    path = (project / name).resolve()
    if (stage == "初中" and path.is_relative_to(directory.resolve())
            and path.suffix.lower() == ".png" and path.is_file()):
        return path
    return None


def read_questions(project, index=None):
    uri = (project / (index or index_location(project)) / "章节题库.sqlite3").as_uri()
    with closing(sqlite3.connect(uri + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        return {row["id"]: row for row in db.execute("SELECT * FROM question WHERE review='逐题复算'")}


def paper(row):
    return f'{row["paper"]} 第 {row["number"]} 题'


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
        parser.exit(1, str(error) + "\n")


if __name__ == "__main__":
    main()
