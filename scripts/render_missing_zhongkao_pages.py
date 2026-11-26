"""从只读原卷渲染中考缺图题定位页，并把可定位的图裁到待核区。"""

import argparse
from collections import defaultdict
from contextlib import closing
import csv
from pathlib import Path
import re
import sqlite3

import fitz

from slice_junior_from_source import DB_FILE, EXAM, FIGURE_TODO, MARKDOWN_LINK, ROOT, material_rows, read_tsv, source_dir

DPI = 200
CORE = ROOT / "core"
LOCAL = ROOT / "local_records/figure_crop_review"
FIGURES = CORE / "data/zhongkao_figures"
PENDING = FIGURES / "pending"
QUESTION = re.compile(r"^\s*(\d{1,2})\s*[.．、]\s*\D")
ANSWER = re.compile(r"参考答案|试题解析|参考解答|答案与解析|评分参考")
PAGE_BREAK = re.compile(r"^\s*(?:二、填空题|三、解答题|第二部分|参考答案|试题解析)")
PNG_HEADER = b"\x89PNG\r\n\x1a\n"


def safe_output(path):
    if path.is_symlink() or path.resolve() != path:
        raise ValueError(f"输出路径含符号链接：{path}")
    return path


def paper_path(source, relative):
    base = source / EXAM / "原卷"
    path = source / relative
    if (not path.is_relative_to(base) or path.suffix.lower() != ".pdf" or
            path.is_symlink() or path.resolve() != path or not path.is_file()):
        raise ValueError(f"原卷未命中：{relative}")
    return path


def question_texts():
    database = (CORE / DB_FILE).as_uri() + "?mode=ro&immutable=1"
    with closing(sqlite3.connect(database, uri=True)) as db:
        return {qid: (number, student) for qid, number, student in db.execute(
            "SELECT id, number, student_ready FROM question WHERE review='逐题复算'")}


def text_lines(page):
    blocks = page.get_text("dict", flags=fitz.TEXTFLAGS_DICT & ~fitz.TEXT_PRESERVE_IMAGES)["blocks"]
    lines = []
    for block in blocks:
        for line in block.get("lines", []):
            content = "".join(span["text"] for span in line["spans"]).strip()
            if content:
                lines.append((content, fitz.Rect(line["bbox"])))
    return sorted(lines, key=lambda item: (item[1].y0, item[1].x0))


def number_from(title):
    return QUESTION.match(title)


def find_page(document, number):
    candidates = []
    for page in document:
        lines = text_lines(page)
        if any(ANSWER.match(text) for text, _ in lines[:7]):
            break
        if any(match and match[1] == number for text, _ in lines if (match := number_from(text))):
            candidates.append(page.number + 1)
    if len(candidates) != 1:
        raise ValueError(f"第 {number} 题没有唯一可确认的卷页，候选 {candidates}")
    return candidates


def text_crop(page, number):
    """只在题号与下一个版面边界清晰时提取其中的原图。"""
    lines = text_lines(page)
    matches = [box for text, box in lines if (match := number_from(text)) and match[1] == number]
    if len(matches) != 1:
        return None
    start = matches[0]
    boundaries = [box.y0 for text, box in lines if box.y0 > start.y1 and
                  ((number_from(text) and abs(box.x0 - start.x0) < 24) or PAGE_BREAK.search(text))]
    # 有明确下一题或分区标题才采用自动裁图。
    if not boundaries:
        return None
    end = min(boundaries)
    candidates = []
    for block in page.get_image_info():
        box = fitz.Rect(block["bbox"])
        if (box.y0 >= start.y0 - 3 and box.y1 <= end - 1 and
                box.width >= 24 and box.height >= 24 and box.get_area() < page.rect.get_area() / 2):
            candidates.append(box)
    if not candidates:
        return None
    crop = fitz.Rect(candidates[0])
    for box in candidates[1:]:
        crop |= box
    return (crop + (-3, -3, 3, 3)) & page.rect


def read_boxes():
    path = FIGURES / "裁切坐标.tsv"
    if not path.is_file():
        return {}
    boxes = {}
    for row in read_tsv(path):
        key = row["题号"], int(row["PDF页"])
        if key in boxes:
            raise ValueError(f"裁切坐标重复：{key}")
        values = tuple(float(row[name]) for name in ("左", "上", "右", "下"))
        if not (0 <= values[0] < values[2] <= 1 and 0 <= values[1] < values[3] <= 1):
            raise ValueError(f"裁切坐标越界：{key}")
        boxes[key] = values
    return boxes


def render_png(page, destination, box=None):
    safe_output(destination)
    png = page.get_pixmap(dpi=DPI, clip=box, alpha=False)
    if png.width == 0 or png.height == 0:
        raise ValueError(f"裁图为空：{destination.name}")
    png.save(destination)
    with destination.open("rb") as handle:
        if handle.read(8) != PNG_HEADER:
            raise ValueError(f"PNG 生成失败：{destination.name}")


def summary(body):
    body = MARKDOWN_LINK.sub("", body)
    body = " ".join(body.replace("|", "／").split())
    return body[:148] + ("…" if len(body) > 148 else "")


def run(source):
    todo = list(material_rows((CORE / FIGURE_TODO).read_text(encoding="utf-8")))
    if len(todo) != 36 or len({row[0] for row in todo}) != 36:
        raise ValueError("应有 36 道不同题号的待取图题")
    texts = question_texts()
    boxes = read_boxes()
    for path in (LOCAL / "卷页", PENDING):
        safe_output(path).mkdir(parents=True, exist_ok=True)
    grouped = defaultdict(list)
    for row in todo:
        grouped[row[4]].append(row)
    inventory, errors = {}, []
    for relative, rows in grouped.items():
        try:
            source_pdf = paper_path(source, relative)
            with fitz.open(source_pdf) as doc:
                for qid, _, chapter, _, _, pages in rows:
                    try:
                        number, stem = texts[qid]
                        digits = re.findall(r"\d+", pages)
                        selected = [int(page) for page in digits] if digits else find_page(doc, number)
                        if not selected or any(page < 1 or page > len(doc) for page in selected):
                            raise ValueError(f"卷页不存在：{pages}")
                        full_pages, crops = [], []
                        for page_no in selected:
                            page = doc[page_no - 1]
                            page_name = f"{source_pdf.parent.name}-{source_pdf.stem}-p{page_no:02}.png"
                            image = LOCAL / "卷页" / page_name
                            if image not in full_pages and not any(image in item["pages"] for item in inventory.values()):
                                render_png(page, image)
                            full_pages.append(image)
                            override = boxes.get((qid, page_no))
                            if override:
                                w, h = page.rect.width, page.rect.height
                                box = fitz.Rect(override[0] * w, override[1] * h, override[2] * w, override[3] * h)
                            else:
                                box = text_crop(page, number)
                            if box is not None and not box.is_empty:
                                path = PENDING / f"{qid}-p{page_no:02}.png"
                                render_png(page, path, box)
                                crops.append(path)
                        inventory[qid] = {"chapter": chapter, "source": relative, "selected": selected,
                                          "pages": full_pages, "crops": crops, "summary": summary(stem)}
                    except (OSError, ValueError, KeyError, RuntimeError) as error:
                        errors.append((qid, f"{relative} · {error}"))
        except (OSError, ValueError, RuntimeError) as error:
            errors.extend((row[0], f"{relative} · {error}") for row in rows)

    review = [
        "# 36 道中考题卷页核对",
        "",
        "逐题核对题号、条件、原图与选项。裁图均标为「待人工核图」。有些题需要完整选项、图表或跨页材料。",
        "",
        "| 题号 | 教材章 | 200 DPI 原卷页图 | 待人工核图 | 题干摘要 |",
        "| --- | --- | --- | --- | --- |",
    ]
    receipt = []
    for qid, *_ in todo:
        if qid not in inventory:
            continue
        entry = inventory[qid]
        pictures = "、".join(f"[第 {number} 页](<{path.relative_to(LOCAL).as_posix()}>)"
                            for number, path in zip(entry["selected"], entry["pages"]))
        pending = "、".join(f"[待人工核图](<../../{path.relative_to(ROOT).as_posix()}>)"
                           for path in entry["crops"]) or "请按卷页核对"
        review.append(f'| {qid} | {entry["chapter"]} | {pictures} | {pending} | {entry["summary"]} |')
        receipt.append((qid, entry["chapter"], entry["source"], ",".join(map(str, entry["selected"])),
                        "|".join(path.name for path in entry["pages"]),
                        "|".join(path.name for path in entry["crops"])))
    if errors:
        review.extend(("", "## 未定位", ""))
        review.extend(f"- {qid} · {error}" for qid, error in errors)
    safe_output(LOCAL / "核对清单.md").write_text("\n".join(review) + "\n", encoding="utf-8")
    with safe_output(FIGURES / "渲染索引.tsv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, delimiter="\t", lineterminator="\n")
        writer.writerow(("题号", "章节", "原卷相对路径", "PDF页", "本地页图", "待核裁图"))
        writer.writerows(receipt)
    unique_pages = {path for entry in inventory.values() for path in entry["pages"]}
    count = sum(len(entry["crops"]) for entry in inventory.values())
    print(f"定位 {len(inventory)}/36 道题，渲染 {len(unique_pages)} 个不同卷页（{DPI} DPI），待核裁图 {count} 张")
    for qid, error in errors:
        print(f"未命中 {qid} · {error}")
    return int(bool(errors))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, help="数学教学与复习原库；默认使用同级原库")
    args = parser.parse_args()
    try:
        return run(source_dir(args.source))
    except (OSError, ValueError, RuntimeError, sqlite3.Error) as error:
        parser.exit(1, f"取图失败：{error}\n")


if __name__ == "__main__":
    raise SystemExit(main())
