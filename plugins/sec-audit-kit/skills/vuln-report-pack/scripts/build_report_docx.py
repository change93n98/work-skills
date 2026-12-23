#!/usr/bin/env python3
"""Build a standardized vulnerability analysis Word report (.docx) from Markdown.

Guarantees native Word Heading 1 / Heading 2 / Heading 3 styles (proper outline levels
so the Word Navigation Pane / Table of Contents always works), clean tables, shaded
code blocks, East-Asian font compatibility, and auto-sized inline images.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import List, Optional

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Inches, Pt, RGBColor

IMG_RE = re.compile(r"^!\[([^\]]*)\]\(([^)]+)\)\s*$")
HEADING_RE = re.compile(r"^(#{1,4})\s+(.+?)\s*$")
BULLET_RE = re.compile(r"^\s*[-*]\s+(.+)$")
ORDERED_RE = re.compile(r"^\s*\d+\.\s+(.+)$")
INLINE_TOKEN_RE = re.compile(r"(\*\*[^*]+\*\*|`[^`]+`)")


def set_east_asia_font(style_or_run, font_name: str) -> None:
    font = style_or_run.font
    font.name = font_name
    rpr = style_or_run._element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = OxmlElement("w:rFonts")
        rpr.insert(0, rfonts)
    rfonts.set(qn("w:eastAsia"), font_name)


def configure_styles(doc: Document, cn_font: str) -> None:
    normal = doc.styles["Normal"]
    set_east_asia_font(normal, cn_font)
    normal.font.size = Pt(10.5)
    normal.paragraph_format.space_after = Pt(5)
    normal.paragraph_format.line_spacing = 1.25

    heading_specs = [
        ("Heading 1", 15, RGBColor(0x1F, 0x3A, 0x68), 12, 6),
        ("Heading 2", 13, RGBColor(0x1F, 0x4E, 0x79), 10, 4),
        ("Heading 3", 11.5, RGBColor(0x2E, 0x5B, 0x88), 8, 3),
        ("Heading 4", 10.5, RGBColor(0x33, 0x33, 0x33), 6, 2),
    ]
    for style_name, size_pt, color, before_pt, after_pt in heading_specs:
        if style_name in doc.styles:
            st = doc.styles[style_name]
            set_east_asia_font(st, cn_font)
            st.font.size = Pt(size_pt)
            st.font.bold = True
            st.font.color.rgb = color
            st.paragraph_format.space_before = Pt(before_pt)
            st.paragraph_format.space_after = Pt(after_pt)


def shade_paragraph(paragraph, fill_hex: str) -> None:
    ppr = paragraph._p.get_or_add_pPr()
    shd = parse_xml(f'<w:shd {nsdecls("w")} w:fill="{fill_hex}"/>')
    ppr.append(shd)


def shade_cell(cell, fill_hex: str) -> None:
    tcpr = cell._tc.get_or_add_tcPr()
    shd = parse_xml(f'<w:shd {nsdecls("w")} w:fill="{fill_hex}"/>')
    tcpr.append(shd)


def add_inline_runs(paragraph, text: str, cn_font: str) -> None:
    parts = INLINE_TOKEN_RE.split(text)
    for part in parts:
        if not part:
            continue
        if part.startswith("**") and part.endswith("**") and len(part) > 4:
            run = paragraph.add_run(part[2:-2])
            run.bold = True
            set_east_asia_font(run, cn_font)
        elif part.startswith("`") and part.endswith("`") and len(part) > 2:
            run = paragraph.add_run(part[1:-1])
            run.font.name = "Consolas"
            run.font.size = Pt(9.5)
            run.font.color.rgb = RGBColor(0x8B, 0x1A, 0x1A)
        else:
            run = paragraph.add_run(part)
            set_east_asia_font(run, cn_font)


def add_code_block(doc: Document, lines: List[str]) -> None:
    p = doc.add_paragraph()
    p.paragraph_format.left_indent = Inches(0.15)
    p.paragraph_format.right_indent = Inches(0.15)
    p.paragraph_format.space_before = Pt(4)
    p.paragraph_format.space_after = Pt(6)
    p.paragraph_format.line_spacing = 1.08
    shade_paragraph(p, "F3F4F6")
    run = p.add_run("\n".join(lines))
    run.font.name = "Consolas"
    run.font.size = Pt(8.8)
    run.font.color.rgb = RGBColor(0x1F, 0x29, 0x37)


def is_table_separator(line: str) -> bool:
    stripped = line.strip().strip("|").replace(" ", "")
    if not stripped:
        return False
    cells = stripped.split("|")
    return all(set(c) <= {"-", ":"} and "-" in c for c in cells)


def split_table_row(line: str) -> List[str]:
    text = line.strip()
    if text.startswith("|"):
        text = text[1:]
    if text.endswith("|"):
        text = text[:-1]
    return [c.strip() for c in text.split("|")]


def add_markdown_table(doc: Document, table_lines: List[str], cn_font: str) -> None:
    rows = [split_table_row(l) for l in table_lines]
    if len(rows) >= 2 and is_table_separator(table_lines[1]):
        header = rows[0]
        body = rows[2:]
    else:
        header = rows[0]
        body = rows[1:]

    col_count = max(len(header), *(len(r) for r in body)) if body else len(header)
    table = doc.add_table(rows=1 + len(body), cols=col_count)
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.style = "Table Grid"

    for c_idx in range(col_count):
        cell = table.rows[0].cells[c_idx]
        shade_cell(cell, "E8EEF5")
        p = cell.paragraphs[0]
        p.paragraph_format.space_after = Pt(2)
        text = header[c_idx] if c_idx < len(header) else ""
        run = p.add_run(text)
        run.bold = True
        run.font.size = Pt(9.5)
        set_east_asia_font(run, cn_font)

    for r_idx, row_data in enumerate(body, start=1):
        for c_idx in range(col_count):
            cell = table.rows[r_idx].cells[c_idx]
            p = cell.paragraphs[0]
            p.paragraph_format.space_after = Pt(2)
            text = row_data[c_idx] if c_idx < len(row_data) else ""
            add_inline_runs(p, text, cn_font)
            for r in p.runs:
                if r.font.size is None:
                    r.font.size = Pt(9.2)


def render_markdown_to_docx(
    md_text: str,
    output_path: Path,
    base_dir: Path,
    doc_title: Optional[str],
    cn_font: str,
) -> dict:
    doc = Document()
    configure_styles(doc, cn_font)

    for section in doc.sections:
        section.top_margin = Inches(0.8)
        section.bottom_margin = Inches(0.8)
        section.left_margin = Inches(0.85)
        section.right_margin = Inches(0.85)

    heading_counts = {1: 0, 2: 0, 3: 0, 4: 0}
    image_count = 0
    table_count = 0

    if doc_title:
        title_p = doc.add_paragraph()
        title_p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        title_p.paragraph_format.space_after = Pt(12)
        r = title_p.add_run(doc_title)
        r.bold = True
        r.font.size = Pt(18)
        r.font.color.rgb = RGBColor(0x11, 0x2A, 0x46)
        set_east_asia_font(r, cn_font)

    lines = md_text.splitlines()
    idx = 0
    in_code = False
    code_buf: List[str] = []

    while idx < len(lines):
        line = lines[idx]

        if line.strip().startswith("```"):
            if in_code:
                add_code_block(doc, code_buf)
                code_buf = []
                in_code = False
            else:
                in_code = True
                code_buf = []
            idx += 1
            continue

        if in_code:
            code_buf.append(line)
            idx += 1
            continue

        if not line.strip():
            idx += 1
            continue

        # Markdown table block
        if line.strip().startswith("|") and idx + 1 < len(lines) and is_table_separator(lines[idx + 1]):
            tbl_lines = [line, lines[idx + 1]]
            idx += 2
            while idx < len(lines) and lines[idx].strip().startswith("|"):
                tbl_lines.append(lines[idx])
                idx += 1
            add_markdown_table(doc, tbl_lines, cn_font)
            table_count += 1
            continue

        # Headings -> Native Word Heading 1..4 (guaranteed Navigation Pane outline)
        m_head = HEADING_RE.match(line)
        if m_head:
            level = min(len(m_head.group(1)), 4)
            text = m_head.group(2).strip()
            p = doc.add_heading("", level=level)
            add_inline_runs(p, text, cn_font)
            heading_counts[level] += 1
            idx += 1
            continue

        # Image line: ![caption](path)
        m_img = IMG_RE.match(line.strip())
        if m_img:
            caption = m_img.group(1).strip()
            raw_path = m_img.group(2).strip()
            img_path = Path(raw_path)
            if not img_path.is_absolute():
                img_path = (base_dir / img_path).resolve()
            if img_path.is_file():
                p = doc.add_paragraph()
                p.alignment = WD_ALIGN_PARAGRAPH.CENTER
                p.add_run().add_picture(str(img_path), width=Inches(6.0))
                image_count += 1
                if caption:
                    cap_p = doc.add_paragraph()
                    cap_p.alignment = WD_ALIGN_PARAGRAPH.CENTER
                    cap_p.paragraph_format.space_after = Pt(8)
                    cr = cap_p.add_run(caption)
                    cr.font.size = Pt(9)
                    cr.font.color.rgb = RGBColor(0x55, 0x55, 0x55)
                    set_east_asia_font(cr, cn_font)
            else:
                p = doc.add_paragraph()
                add_inline_runs(p, f"[Image missing: {raw_path}]", cn_font)
            idx += 1
            continue

        # Lists
        m_bul = BULLET_RE.match(line)
        if m_bul:
            p = doc.add_paragraph(style="List Bullet")
            add_inline_runs(p, m_bul.group(1).strip(), cn_font)
            idx += 1
            continue

        m_ord = ORDERED_RE.match(line)
        if m_ord:
            p = doc.add_paragraph(style="List Number")
            add_inline_runs(p, m_ord.group(1).strip(), cn_font)
            idx += 1
            continue

        # Blockquote
        if line.lstrip().startswith(">"):
            quote_text = line.lstrip()[1:].strip()
            p = doc.add_paragraph()
            p.paragraph_format.left_indent = Inches(0.25)
            shade_paragraph(p, "EEF4FB")
            add_inline_runs(p, quote_text, cn_font)
            idx += 1
            continue

        # Normal paragraph
        p = doc.add_paragraph()
        add_inline_runs(p, line.strip(), cn_font)
        idx += 1

    if in_code and code_buf:
        add_code_block(doc, code_buf)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(output_path))
    return {
        "output": str(output_path),
        "headings": heading_counts,
        "tables": table_count,
        "images": image_count,
    }


def parse_args(argv: List[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Generate a native-heading .docx vulnerability report from Markdown.")
    parser.add_argument("--input", required=True, type=Path, help="Source Markdown report path")
    parser.add_argument("--output", required=True, type=Path, help="Output .docx path")
    parser.add_argument("--title", help="Optional centered document title banner above Heading 1 sections")
    parser.add_argument("--base-dir", type=Path, help="Base directory for resolving relative image paths")
    parser.add_argument("--cn-font", default="Microsoft YaHei", help="East-Asian font name (default: Microsoft YaHei)")
    return parser.parse_args(argv)


def main(argv: List[str]) -> int:
    args = parse_args(argv)
    if not args.input.is_file():
        print(f"ERROR: input Markdown file not found: {args.input}", file=sys.stderr)
        return 2

    md_text = args.input.read_text(encoding="utf-8")
    base_dir = (args.base_dir or args.input.parent).resolve()
    stats = render_markdown_to_docx(
        md_text=md_text,
        output_path=args.output.resolve(),
        base_dir=base_dir,
        doc_title=args.title,
        cn_font=args.cn_font,
    )
    h = stats["headings"]
    print(
        f"Built {stats['output']} "
        f"(H1={h[1]}, H2={h[2]}, H3={h[3]}, tables={stats['tables']}, images={stats['images']})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
