"""核对初中仓库、题面隔离、技能部署和验算测试。"""

import argparse
import fnmatch
from collections import Counter
from contextlib import closing
import os
from pathlib import Path
import re
import sqlite3
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.parse import unquote, urlsplit

from slice_junior_from_source import (
    ANCHOR, CHOICE_LABELS, DB_FILE, EDITION, FIGURE_TODO, MARKDOWN_LINK, PAIR, PREP, ROOT,
    SUMMARY, forbidden, markdown_destination, material_rows, read_tsv,
)

CORE = ROOT / "core"
CURRICULUM = CORE / "references/教材章节/初中"
SKILLS = (
    ROOT / "dsh-plugin/SKILL.md",
    ROOT / ".dsh/skills/parent-junior-math/SKILL.md",
    ROOT / ".agents/skills/parent-junior-math/SKILL.md",
)
IGNORED = {
    ".env", ".env.*", ".venv/", "__pycache__/", "*.pdf", "*.zip", "data_heavy/", "logs/",
    "local_records/", ".验收/", "tmp/",
}
PRIVATE_MARKER = re.compile(
    r"(?m)^[ \t]*(?:[#>\-*]+[ \t]*)?(?:\*\*|【)?"
    r"(?:参考答案|标准答案|参考解答|答案|解答|解析|提示语?|思路|易错点|考点|共同技能|解法|教师答案|家长核对区)"
    r"(?:\*\*|】)?(?:[ \t]*[:：]|[ \t]*$)"
)
RETEST_HINT = re.compile(r"(?m)^[ \t]*(?:请|可以|可|不妨|先|注意|记得).{0,10}(?:试着|从图中找|画辅助线|代入|因式分解|换元|通分|列式|验根|想想)")

 
def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def verify_skills():
    bodies = [path.read_bytes() for path in SKILLS]
    require(all(body == bodies[0] for body in bodies), "三份技能内容不一致")
    match = re.match(r"^---\nname: ([a-z0-9]+(?:-[a-z0-9]+)*)\ndescription: ([^\n]+)\n---\n",
                     bodies[0].decode("utf-8"))
    require(match and match[1] == "parent-junior-math" and 0 < len(match[2]) <= 1024
            and re.search(r"[\u4e00-\u9fff]", match[2]) and match[2] == match[2].strip()
            and not re.search(r'[:<>\[\]{}#&*!|>\t]', match[2]),
            "技能元数据应是有效 YAML，包含 parent-junior-math 和中文描述")


def verify_curriculum():
    chapters = {row["chapter_id"]: row for row in read_tsv(CURRICULUM / "教材章节.tsv")
                if row["edition"] == EDITION}
    sections = {f'{row["chapter_id"]}-{row["section_no"]}': row for row in read_tsv(CURRICULUM / "教材课节.tsv")
                if row["chapter_id"] in chapters}
    require(len(chapters) == 34 and len(sections) == 99, f"主线只有 {len(chapters)} 章、{len(sections)} 节")
    require({row["章ID"] for row in read_tsv(CORE / SUMMARY / "章题覆盖.tsv")} == set(chapters),
            "逐章覆盖表未对齐教材")
    require({row["编号"] for row in read_tsv(CORE / PREP / "覆盖清单.tsv")} == set(sections),
            "课节覆盖表未对齐教材")
    require({row["课节ID"] for row in read_tsv(CORE / PAIR / "主线课节真题训练覆盖.tsv")} == set(sections),
            "配对覆盖表未对齐教材")
    for code, row in sections.items():
        chapter = row["chapter_id"]
        path = CORE / PREP / "初中" / chapters[chapter]["volume"] / chapter / code
        for name in ("教案.md", "学生练习.md", "教师答案.md", "无提示复测.md"):
            require((path / name).is_file(), f"缺初中课节包：{path.relative_to(ROOT) / name}")
    require(len(list(material_rows((CORE / FIGURE_TODO).read_text(encoding="utf-8")))) == 36, "缺图清单未满 36 题")
    with closing(sqlite3.connect((CORE / DB_FILE).as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        for table in ("chapter", "question"):
            require(db.execute(f"SELECT DISTINCT stage FROM {table}").fetchall() == [("初中",)],
                    f"SQLite {table} 含其他学段或为空")
        require(db.execute("PRAGMA quick_check").fetchone() == ("ok",), "初中 SQLite 未通过完整性检查")
        size = db.execute("SELECT COUNT(*) FROM question WHERE review = '逐题复算'").fetchone()[0]
        require(size > 0, "题库缺少已复算中考题")
    print(f"  34 章、99 节、{size} 道存档复算题")


def run_python(*args):
    environment = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1")
    result = subprocess.run([sys.executable, "-B", *map(str, args)], cwd=ROOT, env=environment,
                            capture_output=True, text=True, encoding="utf-8", timeout=120)
    require(result.returncode == 0, f'命令失败 {" ".join(map(str, args))}\n{result.stdout}{result.stderr}')
    return result.stdout


def verify_search():
    search = run_python("core/scripts/章节真题.py", "search", "--chapter", "RJ24-J05", "--audit-only", "--limit", "2")
    require("展示 2 道" in search, "章节真题查询未返回两题")
    checked = run_python("core/scripts/课节真题训练.py", "check")
    with TemporaryDirectory() as tmp:
        target = Path(tmp) / "样例题单"
        run_python("core/scripts/中考训练.py", "pack", "--chapter", "RJ24-J05", "--limit", "1", "--output", target)
        require((target / "学生题.md").is_file() and (target / "教师答案.md").is_file(), "练习与答案未独立导出")
        require(not PRIVATE_MARKER.search((target / "学生题.md").read_text(encoding="utf-8")), "练习导出混入答案")
    print(f"  {checked.strip()}")


def core_files():
    return sorted(path for path in CORE.rglob("*") if path.is_file() or path.is_symlink())


def verify_core_boundary():
    illegal = [str(path.relative_to(ROOT)) for path in core_files()
               if path.is_symlink() or (forbidden(path.relative_to(CORE))
                                        and not (path.suffix == ".pyc" and "__pycache__" in path.parts))]
    require(not illegal, "核心目录有禁止文件：\n" + "\n".join(illegal))


def private_link(link):
    name = unquote(urlsplit(markdown_destination(link["target"])).path).rsplit("/", 1)[-1]
    return bool(re.search(r"(?:教师|家长核对|答案|解析|教案|选题记录|待人工核图|pending)", name))


def verify_student_pages():
    pages = [path for path in core_files()
             if path.name in CHOICE_LABELS or path.name == "无提示换题复测.md"]
    violations = []
    for path in pages:
        body = path.read_text(encoding="utf-8-sig")
        if (PRIVATE_MARKER.search(body) or any(map(private_link, MARKDOWN_LINK.finditer(body)))
                or (("复测" in path.name or path.name == "首练.md") and RETEST_HINT.search(body))):
            violations.append(str(path.relative_to(ROOT)))
    require(not violations, "发给孩子的题面有疑似答案或提示：\n" + "\n".join(violations))
    print(f"  核对 {len(pages)} 份学生题面")


def trackable_files():
    if (ROOT / ".git").exists():
        output = subprocess.check_output(
            ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"], cwd=ROOT,
        )
        return sorted({ROOT / os.fsdecode(path) for path in output.split(b"\0") if path})
    # 初始化前仍检查常规工作树，保留所有未忽略的目录。
    files = []
    ignores = {pattern for pattern in IGNORED if not pattern.endswith("/")}
    ignores |= {"*.[pP][dD][fF]", "*.[zZ][iI][pP]", ".DS_Store"}
    ignored_dirs = {entry[:-1] for entry in IGNORED if entry.endswith("/")} | {".git", ".pytest_cache"}
    for folder, directories, filenames in os.walk(ROOT):
        directories[:] = [name for name in directories if name not in ignored_dirs]
        files.extend(Path(folder) / name for name in filenames
                     if not any(fnmatch.fnmatchcase(name, pattern) for pattern in ignores))
    return sorted(files)


def verify_tracking():
    rules = set((ROOT / ".gitignore").read_text(encoding="utf-8").splitlines())
    require(IGNORED <= rules, "缺少忽略规则：" + "、".join(sorted(IGNORED - rules)))
    files = trackable_files()
    illegal = [str(path.relative_to(ROOT)) for path in files if path.is_symlink() or forbidden(path.relative_to(ROOT))]
    require(not illegal, "发现禁止纳入 Git 的文件：\n" + "\n".join(illegal))
    essential = {*SKILLS, ROOT / "SPEC.md", ROOT / "README.md", CORE / DB_FILE}
    require(essential <= set(files), "有必需文件被 Git 忽略")
    if (ROOT / ".git").exists():
        checks = (".env", "nested/.env.local", "test.pdf", "test.PDF", "test.zip", "test.ZIP",
                  ".venv/sample", "core/__pycache__/a.pyc", "data_heavy/sample", "logs/sample",
                  "local_records/sample", ".验收/sample", "tmp/sample")
        result = subprocess.run(["git", "check-ignore", "--stdin", "--no-index", "-z"], cwd=ROOT, capture_output=True,
                                input="\0".join(checks) + "\0", text=True, encoding="utf-8")
        require(result.returncode == 0 and set(result.stdout.rstrip("\0").split("\0")) == set(checks), "Git 忽略规则实测有缺项")
    size = sum(path.stat().st_size for path in files)
    require(size < 30_000_000, f"Git 候选体积 {size / 1_000_000:.2f} MB 超出规格")
    print(f"  Git 候选 {len(files)} 个文件，{size / 1_000_000:.2f} MB")


def doc_anchors(text):
    anchors = {one or two for one, two in ANCHOR.findall(text)}
    headings = re.findall(r"(?m)^#{1,6}\s+(.+?)\s*#*\s*$", text)
    for title in headings:
        slug = re.sub(r"[^\w\- ]", "", title.casefold()).replace(" ", "-")
        anchors.add(slug)
    return anchors


def verify_links():
    files = trackable_files()
    documents = {path: path.read_text(encoding="utf-8-sig") for path in files if path.suffix == ".md"}
    anchors = {path: doc_anchors(body) for path, body in documents.items()}
    failures = set()
    checked = 0
    for path, body in documents.items():
        for match in MARKDOWN_LINK.finditer(body):
            raw = markdown_destination(match["target"])
            url = urlsplit(raw)
            if url.scheme or url.netloc:
                continue
            target = (path.parent / unquote(url.path)).resolve() if url.path else path
            fragment = unquote(url.fragment)
            if not target.is_relative_to(ROOT) or not target.exists():
                failures.add(f"{path.relative_to(ROOT)} → {raw}")
            elif fragment and target in anchors and fragment not in anchors[target]:
                failures.add(f"{path.relative_to(ROOT)} → {raw}（未找到锚点）")
            checked += 1
    require(not failures, "本地文档链接失效：\n" + "\n".join(sorted(failures)))
    print(f"  {checked} 条本地文档链接可达")



def verify_png(path, dpi=None):
    with path.open("rb") as handle:
        require(handle.read(8) == b"\x89PNG\r\n\x1a\n", f"文件缺 PNG 签名：{path}")
        size, chunk, width, height = struct.unpack(">I4sII", handle.read(16))
        require(chunk == b"IHDR" and size == 13 and width > 0 and height > 0, f"图像无有效尺寸：{path}")
        handle.seek(8)
        if dpi is not None:
            while length_type := handle.read(8):
                length, chunk = struct.unpack(">I4s", length_type)
                if chunk == b"pHYs" and length == 9:
                    x, y, unit = struct.unpack(">IIB", handle.read(9))
                    require(unit == 1 and round(x * 0.0254) == dpi and round(y * 0.0254) == dpi,
                            f"图像 DPI 有误：{path}")
                    return
                if chunk == b"IDAT":
                    break
                handle.seek(length + 4, os.SEEK_CUR)
            raise ValueError(f"图像缺少 DPI 信息：{path}")


def verify_rendered():
    folder = CORE / "data/zhongkao_figures"
    local = ROOT / "local_records/figure_crop_review"
    todo = {row[0]: (row[2], row[4]) for row in material_rows((CORE / FIGURE_TODO).read_text(encoding="utf-8"))}
    receipt = list(read_tsv(folder / "渲染索引.tsv"))
    require(len(receipt) == len(todo) == 36 and {row["题号"] for row in receipt} == set(todo),
            "缺图题渲染索引未覆盖全部 36 道")
    pending, pages = set(), set()
    for row in receipt:
        title = row["题号"]
        require((row["章节"], row["原卷相对路径"]) == todo[title], f"原卷来源不符：{title}")
        numbers = row["PDF页"].split(",")
        require(all(re.fullmatch(r"[1-9]\d*", number) for number in numbers), f"卷页未定位：{title}")
        images = row["本地页图"].split("|")
        require(len(images) == len(numbers) and all(Path(image).name == image and image.endswith(".png") for image in images),
                f"渲染页数或路径不符：{title}")
        pages.update(images)
        for name in filter(None, row["待核裁图"].split("|")):
            require(re.fullmatch(re.escape(title) + r"-p\d+\.png", name), f"待核文件名不符：{title}")
            pending.add(name)
            verify_png(folder / "pending" / name, 200)
    require(pending and pending == {path.name for path in (folder / "pending").glob("*.png")},
            "待核图与渲染索引不一致")
    if local.exists():
        review = (local / "核对清单.md").read_text(encoding="utf-8")
        require({match[1] for match in re.finditer(r"(?m)^\| (zk-[\w-]+) \|", review)} == set(todo),
                "本地核对清单缺题")
        for image in pages:
            verify_png(local / "卷页" / image, 200)
    print(f"  36 道题、{len(pages)} 个卷页、{len(pending)} 张待人工核图")


def verify_pairs():
    directory = CORE / "data/paired_geometry"
    groups = list(read_tsv(directory / "配对索引.tsv"))
    expected_chapters = {f"RJ24-J{number}" for number in (14, 20, 21, 26, 29, 30)}
    counts = Counter(row["章节"] for row in groups)
    require(set(counts) == expected_chapters and min(counts.values()) >= 2, "六个章号均需至少 2 组")
    require(len(groups) == len({row["组号"] for row in groups}), "配对组号重复")
    pictures = {row["题号"]: row for row in read_tsv(directory / "图源.tsv")}
    with closing(sqlite3.connect((CORE / DB_FILE).as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        for group in groups:
            code, chapter = group["组号"], group["章节"]
            require(re.fullmatch(re.escape(chapter[5:]) + r"-\d{2}", code), f"配对组号有误：{code}")
            require(group["首练题号"] != group["复测题号"] and group["首练年份"] != group["复测年份"],
                    f"两题需跨年且题号不同：{code}")
            require(group["共同技能"].strip() and group["已学条件"].strip(), f"缺技能或已学要求：{code}")
            folder = directory / chapter / code
            require((folder / "家长核对区.md").is_file(), f"缺家长核对页：{code}")
            for role, label in (("首练", "首练"), ("复测", "无提示换题复测")):
                identifier = group[f"{role}题号"]
                record = db.execute("SELECT year, level, review, material FROM question WHERE id=? AND stage='初中'",
                                    (identifier,)).fetchone()
                require(record and record[:3] == (int(group[f"{role}年份"]), group["层级"], group[f"{role}原库状态"]),
                        f"卷年、原库状态或层级不符：{identifier}")
                page = folder / f"{label}.md"
                stem = page.read_text(encoding="utf-8")
                require(stem.startswith(f"# {label}\n\n") and not PRIVATE_MARKER.search(stem)
                        and not RETEST_HINT.search(stem) and not re.search(r"(?m)^#{2,6} ", stem),
                        f"学生题面夹带标题标签、答案或提示：{code} {role}")
                links = [match for match in MARKDOWN_LINK.finditer(stem) if match["image"]]
                require("如图" not in stem or bool(links), f"题面需要原图：{identifier}")
                for match in links:
                    path = (page.parent / unquote(markdown_destination(match["target"]))).resolve()
                    require(path.is_relative_to(CORE) and "pending" not in path.parts, f"学生题引用待核裁图：{code}")
                    verify_png(path)
                if identifier in pictures:
                    require(pictures[identifier]["原卷相对路径"] == record[3]
                            and (directory / pictures[identifier]["图像"]).is_file(), f"裁图来源不一致：{identifier}")
    print(f"  {len(groups)} 组跨年份配对，6 个章号各至少 2 组")


def verify_harness():
    body = (ROOT / "HARNESS_TEST_PROMPTS.md").read_text(encoding="utf-8")
    require(len(re.findall(r"(?m)^## 场景 [123] ", body)) == 3, "缺 DeepSeek Harness 的三组实测剧本")
    require(body.count("/parent-junior-math") == 3 and "【请家长确认一下】" in body, "有实测触发或确认步骤缺失")


def verify_tests():
    result = run_python("-m", "pytest", "tests/", "-q")
    match = re.search(r"(\d+) passed", result)
    require(match and int(match[1]) >= 25 and "skipped" not in result, "代数边界测试数量不足或出现跳过")
    print(f"  {result.strip().splitlines()[-1]}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--strict", action="store_true")
    args = parser.parse_args()
    checks = [
        ("双端技能部署", verify_skills),
        ("初中教材与索引", verify_curriculum),
        ("核心目录排查", verify_core_boundary),
        ("离线选题", verify_search),
        ("学生题面与答案隔离", verify_student_pages),
        ("Git 候选清单与体积", verify_tracking),
        ("文档链接可达", verify_links),
    ]
    if args.strict:
        checks.extend([
            ("中考卷页与待核裁图", verify_rendered),
            ("跨年份同层级配对", verify_pairs),
            ("DeepSeek Harness 实测剧本", verify_harness),
            ("SymPy 自动验算测试", verify_tests),
        ])
    failed = 0
    for label, check in checks:
        try:
            check()
            print(f"通过 {label}", flush=True)
        except (OSError, ValueError, KeyError, sqlite3.Error, subprocess.SubprocessError, struct.error) as error:
            print(f"失败 {label} · {error}", flush=True)
            failed += 1
    print(f"{len(checks) - failed}/{len(checks)} 项通过")
    return int(failed > 0)


if __name__ == "__main__":
    raise SystemExit(main())
