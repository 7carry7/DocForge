"""Office sources use a section or worksheet ordinal in the legacy page field."""
from hashlib import sha256
from io import BytesIO
import re
from zipfile import ZipFile

from docx import Document
from openpyxl import load_workbook
from openpyxl.utils import get_column_letter


def paragraphs(stream):
    path = {}
    section = paragraph = 0
    for index, p in enumerate(Document(stream).paragraphs, 1):
        text = p.text.strip()
        if not text:
            continue
        heading = re.fullmatch(r"Heading (\d+)", p.style.name, re.I)
        if heading:
            level = int(heading[1])
            path = {k: v for k, v in path.items() if k < level}
            path[level] = text
            paragraph = 0
            continue
        if not paragraph:
            section += 1
        paragraph += 1
        titles = list(path.values())
        label = " / ".join([*titles, f"第 {paragraph} 段"])
        for offset in range(0, len(text), 1800):
            yield text[offset:offset+1800], dict(
                kind="docx", page=section, heading=label, headingPath=titles,
                paragraph=paragraph, documentParagraph=index, offset=offset,
            )


def rows(sheet):
    # Keep physical coordinates even when the sheet contains blank rows or columns.
    if sheet.max_row > 10000 or sheet.max_column > 256 or sheet.max_row * sheet.max_column > 200000:
        raise ValueError("sheet too large")
    for n, row in enumerate(sheet.values, 1):
        values = [str(v).strip() if v is not None else "" for v in row]
        if any(values):
            yield n, values


def spreadsheet(stream):
    book = load_workbook(stream, data_only=True, keep_links=False)
    visible = [s for s in book if s.sheet_state == "visible"]
    units = [r[1] for s in visible if s.title == "说明"
             for _, r in rows(s) if len(r) > 1 and r[0] == "单位"]
    unit = next(iter(units), "")
    for page, sheet in enumerate(visible, 1):
        data = list(rows(sheet))
        if not data:
            continue
        # Key/value notes have no header. A single title or merged group precedes
        # the column names in the two-level business tables.
        notes = sheet.title == "说明"
        depth = 0 if notes else 1
        if not notes and len(data) > 2 and data[0][1].count("") and data[1][1].count("") == 0:
            depth = 2
        group = ""
        headers = []
        for col in range(sheet.max_column):
            if depth == 2:
                group = data[0][1][col] or group
            leaf = data[depth-1][1][col] if depth else ""
            headers.append([v for v in (group, leaf) if v])
        for n, values in data[depth:]:
            populated = [i for i, v in enumerate(values) if v]
            first, last = populated[0], populated[-1]
            span = f"{get_column_letter(first+1)}{n}:{get_column_letter(last+1)}{n}"
            for i in populated:
                cell = f"{get_column_letter(i+1)}{n}"
                context = list(headers[i])
                if i != first:
                    context.insert(0, values[first])
                suffix = unit if not notes and i != first else ""
                text = " ".join([*context, values[i], suffix]).strip()
                yield text, dict(
                    kind="xlsx", page=page, heading=f"{sheet.title}!{cell}",
                    sheet=sheet.title, row=n, rowGroup=span, cell=cell,
                    headers=headers[i], rowLabel=values[first], value=values[i], unit=suffix,
                )


def extract_office(data, filename, version):
    stream = BytesIO(data)
    try:
        with ZipFile(stream) as archive:
            if len(archive.filelist) > 2048 or sum(f.file_size for f in archive.filelist) > 64 << 20:
                raise ValueError("package too large")
        stream.seek(0)
        parts = paragraphs if filename.lower().endswith(".docx") else spreadsheet
        chunks = []
        for text, loc in parts(stream):
            if len(text) > 5000 or len(loc["heading"]) > 250 or len(chunks) >= 50000:
                raise ValueError("content too large")
            key = sha256(f"{version}:{len(chunks)}:{text}".encode()).hexdigest()
            chunks.append(dict(chunkId=key, text=text, location=loc))
        return chunks
    except Exception as exc:
        # Malformed ZIP/XML and invalid library-specific structures are terminal.
        raise ValueError("invalid Office document") from exc
