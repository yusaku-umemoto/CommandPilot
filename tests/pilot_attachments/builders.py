"""試験用の資料を、試験の中で作る部品（架空の中身だけ。アドレスは 192.0.2.0/24 などの文書用）。

Office は zipfile と XML の文字で組み、PDF は pypdfium2、画像は Pillow で作る。
"""

from __future__ import annotations

import io
import struct
import zipfile
from xml.sax.saxutils import escape

NS_W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
NS_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
NS_WP = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
NS_MC = "http://schemas.openxmlformats.org/markup-compatibility/2006"
NS_REL = "http://schemas.openxmlformats.org/package/2006/relationships"
NS_CT = "http://schemas.openxmlformats.org/package/2006/content-types"
REL_BASE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
XML_HEAD = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'


def make_zip(parts: dict[str, bytes | str], *, compression: int = zipfile.ZIP_DEFLATED) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression) as archive:
        for name, content in parts.items():
            archive.writestr(name, content if isinstance(content, bytes) else content.encode("utf-8"))
    return buffer.getvalue()


def rels(entries: list[tuple[str, str, str]], *, external: tuple[str, ...] = ()) -> str:
    """関係の表。entries は (Id, Type の最後の名前, Target)。external は外を指す Target の並び。"""
    body = "".join(f'<Relationship Id="{i}" Type="{REL_BASE}/{t}" Target="{target}"/>' for i, t, target in entries)
    body += "".join(
        f'<Relationship Id="x{n}" Type="{REL_BASE}/hyperlink" Target="{escape(target)}" TargetMode="External"/>'
        for n, target in enumerate(external)
    )
    return f'{XML_HEAD}<Relationships xmlns="{NS_REL}">{body}</Relationships>'


def content_types(overrides: dict[str, str]) -> str:
    body = "".join(f'<Override PartName="/{part}" ContentType="{kind}"/>' for part, kind in overrides.items())
    return (
        f'{XML_HEAD}<Types xmlns="{NS_CT}"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        f'<Default Extension="xml" ContentType="application/xml"/>{body}</Types>'
    )


# ---- docx ----------------------------------------------------------------------------------------------------------


def para(text: str) -> str:
    return f'<w:p><w:r><w:t xml:space="preserve">{escape(text)}</w:t></w:r></w:p>'


def docx(
    body: str,
    *,
    headers: tuple[str, ...] = (),
    footers: tuple[str, ...] = (),
    footnotes: tuple[str, ...] = (),
    macro: bool = False,
    extra_parts: dict[str, bytes | str] | None = None,
    external_link: str | None = None,
) -> bytes:
    document_rels = []
    parts: dict[str, bytes | str] = {}
    overrides = {"word/document.xml": "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"}
    if macro:
        overrides["word/document.xml"] = "application/vnd.ms-word.document.macroEnabled.main+xml"
    for n, text in enumerate(headers, 1):
        parts[f"word/header{n}.xml"] = f'{XML_HEAD}<w:hdr xmlns:w="{NS_W}">{para(text)}</w:hdr>'
        document_rels.append((f"rIdH{n}", "header", f"header{n}.xml"))
    for n, text in enumerate(footers, 1):
        parts[f"word/footer{n}.xml"] = f'{XML_HEAD}<w:ftr xmlns:w="{NS_W}">{para(text)}</w:ftr>'
        document_rels.append((f"rIdF{n}", "footer", f"footer{n}.xml"))
    if footnotes:
        notes = '<w:footnote w:type="separator" w:id="-1"><w:p><w:r><w:separator/></w:r></w:p></w:footnote>'
        notes += "".join(f'<w:footnote w:id="{n}">{para(text)}</w:footnote>' for n, text in enumerate(footnotes, 1))
        parts["word/footnotes.xml"] = f'{XML_HEAD}<w:footnotes xmlns:w="{NS_W}">{notes}</w:footnotes>'
        document_rels.append(("rIdN", "footnotes", "footnotes.xml"))
    parts.update(extra_parts or {})
    parts["[Content_Types].xml"] = content_types(overrides)
    parts["_rels/.rels"] = rels([("rId1", "officeDocument", "word/document.xml")])
    parts["word/_rels/document.xml.rels"] = rels(document_rels, external=(external_link,) if external_link else ())
    parts["word/document.xml"] = (
        f'{XML_HEAD}<w:document xmlns:w="{NS_W}" xmlns:r="{NS_R}" xmlns:wp="{NS_WP}" xmlns:mc="{NS_MC}" '
        f'xmlns:wps="http://schemas.microsoft.com/office/word/2010/wordprocessingShape" '
        f'xmlns:v="urn:schemas-microsoft-com:vml"><w:body>{body}</w:body></w:document>'
    )
    return make_zip(parts)


def docx_textbox_paragraph(outer: str, inner: str, shape_id: int = 7) -> str:
    """テキストボックス付きの段落。mc:Choice と mc:Fallback の両方に同じ文がある（Word が実際に作る形）。"""
    box = f"<w:txbxContent>{para(inner)}</w:txbxContent>"
    return (
        f'<w:p><w:r><w:t>{escape(outer)}</w:t></w:r><w:r><mc:AlternateContent>'
        f'<mc:Choice Requires="wps"><w:drawing><wp:inline><wp:docPr id="{shape_id}" name="Box"/>'
        f"<wps:wsp><wps:txbx>{box}</wps:txbx></wps:wsp></wp:inline></w:drawing></mc:Choice>"
        f'<mc:Fallback><w:pict><v:shape id="fb{shape_id}"><v:textbox>{box}</v:textbox></v:shape></w:pict></mc:Fallback>'
        f"</mc:AlternateContent></w:r></w:p>"
    )


def docx_table(rows: list[list[str]]) -> str:
    body = "".join("<w:tr>" + "".join(f"<w:tc>{para(cell)}</w:tc>" for cell in row) + "</w:tr>" for row in rows)
    return f"<w:tbl>{body}</w:tbl>"


def docx_sdt(text: str) -> str:
    return f"<w:sdt><w:sdtPr><w:alias w:val=\"x\"/></w:sdtPr><w:sdtContent>{para(text)}</w:sdtContent></w:sdt>"


# ---- xlsx ----------------------------------------------------------------------------------------------------------


def xlsx(
    sheets: dict[str, str],
    *,
    shared: list[str] | None = None,
    shared_xml: str | None = None,
    styles_xml: str | None = None,
    hidden: tuple[str, ...] = (),
    date1904: bool = False,
    macro: bool = False,
) -> bytes:
    """sheets は {シート名: <sheetData> の中身}。"""
    ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    parts: dict[str, bytes | str] = {}
    sheet_tags = []
    workbook_rels = []
    for n, (name, rows) in enumerate(sheets.items(), 1):
        state = ' state="hidden"' if name in hidden else ""
        sheet_tags.append(f'<sheet name="{escape(name)}" sheetId="{n}"{state} r:id="rId{n}"/>')
        workbook_rels.append((f"rId{n}", "worksheet", f"worksheets/sheet{n}.xml"))
        parts[f"xl/worksheets/sheet{n}.xml"] = f'{XML_HEAD}<worksheet xmlns="{ns}"><sheetData>{rows}</sheetData></worksheet>'
    if shared is not None or shared_xml is not None:
        items = shared_xml if shared_xml is not None else "".join(f"<si><t>{escape(s)}</t></si>" for s in shared or [])
        parts["xl/sharedStrings.xml"] = f'{XML_HEAD}<sst xmlns="{ns}">{items}</sst>'
        workbook_rels.append(("rIdS", "sharedStrings", "sharedStrings.xml"))
    if styles_xml is not None:
        parts["xl/styles.xml"] = f'{XML_HEAD}<styleSheet xmlns="{ns}">{styles_xml}</styleSheet>'
        workbook_rels.append(("rIdT", "styles", "styles.xml"))
    pr = '<workbookPr date1904="1"/>' if date1904 else "<workbookPr/>"
    parts["xl/workbook.xml"] = f'{XML_HEAD}<workbook xmlns="{ns}" xmlns:r="{NS_R}">{pr}<sheets>{"".join(sheet_tags)}</sheets></workbook>'
    parts["xl/_rels/workbook.xml.rels"] = rels(workbook_rels)
    parts["_rels/.rels"] = rels([("rId1", "officeDocument", "xl/workbook.xml")])
    kind = "application/vnd.ms-excel.sheet.macroEnabled.main+xml" if macro else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"
    parts["[Content_Types].xml"] = content_types({"xl/workbook.xml": kind})
    return make_zip(parts)


def cell(ref: str, value: str | float | int, *, kind: str | None = None, style: int | None = None, formula: str | None = None) -> str:
    attrs = f' r="{ref}"' + (f' t="{kind}"' if kind else "") + (f' s="{style}"' if style is not None else "")
    f = f"<f>{escape(formula)}</f>" if formula else ""
    v = "" if value == "" else f"<v>{escape(str(value))}</v>"
    return f"<c{attrs}>{f}{v}</c>"


def row(number: int, cells: str, *, hidden: bool = False) -> str:
    return f'<row r="{number}"{" hidden=\"1\"" if hidden else ""}>{cells}</row>'


# ---- pptx ----------------------------------------------------------------------------------------------------------


def pptx(slides: list[str]) -> bytes:
    """slides は、各スライドの <p:spTree> の中の図形の並び。"""
    ns_p = "http://schemas.openxmlformats.org/presentationml/2006/main"
    ns_a = "http://schemas.openxmlformats.org/drawingml/2006/main"
    parts: dict[str, bytes | str] = {}
    ids = []
    pres_rels = []
    for n, shapes in enumerate(slides, 1):
        ids.append(f'<p:sldId id="{255 + n}" r:id="rId{n}"/>')
        pres_rels.append((f"rId{n}", "slide", f"slides/slide{n}.xml"))
        parts[f"ppt/slides/slide{n}.xml"] = (
            f'{XML_HEAD}<p:sld xmlns:p="{ns_p}" xmlns:a="{ns_a}" xmlns:r="{NS_R}"><p:cSld><p:spTree>{shapes}</p:spTree></p:cSld></p:sld>'
        )
    parts["ppt/presentation.xml"] = f'{XML_HEAD}<p:presentation xmlns:p="{ns_p}" xmlns:r="{NS_R}"><p:sldIdLst>{"".join(ids)}</p:sldIdLst></p:presentation>'
    parts["ppt/_rels/presentation.xml.rels"] = rels(pres_rels)
    parts["_rels/.rels"] = rels([("rId1", "officeDocument", "ppt/presentation.xml")])
    parts["[Content_Types].xml"] = content_types({"ppt/presentation.xml": "application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"})
    return make_zip(parts)


def pptx_shape(shape_id: int, name: str, text: str, descr: str = "") -> str:
    d = f' descr="{escape(descr)}"' if descr else ""
    return (
        f'<p:sp><p:nvSpPr><p:cNvPr id="{shape_id}" name="{escape(name)}"{d}/></p:nvSpPr>'
        f"<p:txBody><a:p><a:r><a:t>{escape(text)}</a:t></a:r></a:p></p:txBody></p:sp>"
    )


def pptx_table(shape_id: int, rows: list[list[str]]) -> str:
    body = "".join(
        "<a:tr>" + "".join(f"<a:tc><a:txBody><a:p><a:r><a:t>{escape(c)}</a:t></a:r></a:p></a:txBody></a:tc>" for c in r) + "</a:tr>"
        for r in rows
    )
    return (
        f'<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id="{shape_id}" name="Table"/></p:nvGraphicFramePr>'
        f"<a:graphic><a:graphicData><a:tbl>{body}</a:tbl></a:graphicData></a:graphic></p:graphicFrame>"
    )


def pptx_connector(shape_id: int, start: int, end: int) -> str:
    return (
        f'<p:cxnSp><p:nvCxnSpPr><p:cNvPr id="{shape_id}" name="Link"/><p:cNvCxnSpPr>'
        f'<a:stCxn id="{start}" idx="0"/><a:endCxn id="{end}" idx="1"/></p:cNvCxnSpPr></p:nvCxnSpPr></p:cxnSp>'
    )


# ---- vsdx ----------------------------------------------------------------------------------------------------------


def vsdx(pages: dict[str, str]) -> bytes:
    """pages は {ページ名: <Shapes>…</Shapes><Connects>…</Connects> の中身}。"""
    ns = "http://schemas.microsoft.com/office/visio/2012/main"
    parts: dict[str, bytes | str] = {}
    page_tags = []
    page_rels = []
    for n, (name, content) in enumerate(pages.items(), 1):
        page_tags.append(f'<Page ID="{n}" Name="{escape(name)}"><Rel r:id="rId{n}"/></Page>')
        page_rels.append((f"rId{n}", "page", f"page{n}.xml"))
        parts[f"visio/pages/page{n}.xml"] = f'{XML_HEAD}<PageContents xmlns="{ns}" xmlns:r="{NS_R}">{content}</PageContents>'
    parts["visio/pages/pages.xml"] = f'{XML_HEAD}<Pages xmlns="{ns}" xmlns:r="{NS_R}">{"".join(page_tags)}</Pages>'
    parts["visio/pages/_rels/pages.xml.rels"] = rels(page_rels)
    parts["visio/document.xml"] = f'{XML_HEAD}<VisioDocument xmlns="{ns}"/>'
    parts["visio/_rels/document.xml.rels"] = (
        f'{XML_HEAD}<Relationships xmlns="{NS_REL}"><Relationship Id="rId1" '
        f'Type="http://schemas.microsoft.com/visio/2010/relationships/pages" Target="pages/pages.xml"/></Relationships>'
    )
    parts["_rels/.rels"] = (
        f'{XML_HEAD}<Relationships xmlns="{NS_REL}"><Relationship Id="rId1" '
        f'Type="http://schemas.microsoft.com/visio/2010/relationships/document" Target="visio/document.xml"/></Relationships>'
    )
    parts["[Content_Types].xml"] = content_types({"visio/document.xml": "application/vnd.ms-visio.drawing.main+xml"})
    return make_zip(parts)


def vsdx_shape(shape_id: int, name: str, text: str = "", props: dict[str, str] | None = None) -> str:
    text_xml = f'<Text><cp IX="0"/>{escape(text)}</Text>' if text else ""
    rows = "".join(
        f'<Row N="{escape(k)}"><Cell N="Label" V="{escape(k)}"/><Cell N="Value" V="{escape(v)}"/></Row>' for k, v in (props or {}).items()
    )
    section = f'<Section N="Property">{rows}</Section>' if rows else ""
    return f'<Shape ID="{shape_id}" Name="{escape(name)}" NameU="{escape(name)}">{section}{text_xml}</Shape>'


def vsdx_connect(connector: int, begin: int, end: int) -> str:
    return (
        f'<Connect FromSheet="{connector}" FromCell="BeginX" ToSheet="{begin}" ToCell="PinX"/>'
        f'<Connect FromSheet="{connector}" FromCell="EndX" ToSheet="{end}" ToCell="PinX"/>'
    )


# ---- PDF・画像 -----------------------------------------------------------------------------------------------------


def pdf(pages: list[str], *, image_pages: bool = False) -> bytes:
    """文字を持つ PDF。各ページに 1 つの文を、PDFium の文字として入れる（pypdfium2 のラスタではなく、文字の物体）。"""
    import pypdfium2 as pdfium
    import pypdfium2.raw as raw

    document = pdfium.PdfDocument.new()
    font = raw.FPDFText_LoadStandardFont(document, b"Helvetica")
    for text in pages:
        page = document.new_page(300, 400)
        if text:
            obj = raw.FPDFPageObj_CreateTextObj(document, font, 14.0)
            wide = (text + "\0").encode("utf-16-le")
            buffer = (raw.FPDF_WCHAR * (len(text) + 1)).from_buffer_copy(wide)
            raw.FPDFText_SetText(obj, buffer)
            raw.FPDFPageObj_Transform(obj, 1, 0, 0, 1, 20, 200)
            raw.FPDFPage_InsertObject(page, obj)
            raw.FPDFPage_GenerateContent(page)
        page.close()
    out = io.BytesIO()
    document.save(out)
    document.close()
    return out.getvalue()


def encrypted_pdf(password: str = "secret") -> bytes:
    """パスワード付き（開くのに必要）の PDF。pypdfium2 では書けないので、標準暗号の最小の PDF を手で組む。"""
    import hashlib

    # RC4 40 ビット（V=1, R=2）。ユーザーのパスワードが空でない暗号化の辞書を作る
    padding = bytes.fromhex("28BF4E5E4E758A4164004E56FFFA01082E2E00B6D0683E802F0CA9FE6453697A")

    def rc4(key: bytes, data: bytes) -> bytes:
        s = list(range(256))
        j = 0
        for i in range(256):
            j = (j + s[i] + key[i % len(key)]) % 256
            s[i], s[j] = s[j], s[i]
        out = bytearray()
        i = j = 0
        for byte in data:
            i = (i + 1) % 256
            j = (j + s[i]) % 256
            s[i], s[j] = s[j], s[i]
            out.append(byte ^ s[(s[i] + s[j]) % 256])
        return bytes(out)

    owner_pad = (b"owner-password" + padding)[:32]
    owner_key = hashlib.md5(owner_pad).digest()[:5]
    o_value = rc4(owner_key, (password.encode() + padding)[:32])
    p_value = -4
    file_id = bytes(range(16))
    key = hashlib.md5((password.encode() + padding)[:32] + o_value + struct.pack("<i", p_value) + file_id).digest()[:5]
    u_value = rc4(key, padding)
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 100 100] >>",
        b"<< /Filter /Standard /V 1 /R 2 /O <" + o_value.hex().encode() + b"> /U <" + u_value.hex().encode() + b"> /P -4 >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for n, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{n} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode() + b"0000000000 65535 f \n"
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    trailer = f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R /Encrypt 4 0 R /ID [<{file_id.hex()}> <{file_id.hex()}>] >>\nstartxref\n{xref}\n%%EOF\n"
    out += trailer.encode()
    return bytes(out)


def png(width: int = 64, height: int = 48, *, color=(200, 30, 30), alpha: bool = False, text: dict[str, str] | None = None) -> bytes:
    from PIL import Image, PngImagePlugin

    image = Image.new("RGBA" if alpha else "RGB", (width, height), color + ((128,) if alpha else ()))
    info = PngImagePlugin.PngInfo()
    for key, value in (text or {}).items():
        info.add_text(key, value)
    out = io.BytesIO()
    image.save(out, "PNG", pnginfo=info)
    return out.getvalue()


def jpeg(width: int = 64, height: int = 48, *, exif: bytes | None = None, comment: bytes | None = None, xmp: bytes | None = None) -> bytes:
    from PIL import Image

    image = Image.new("RGB", (width, height), (20, 90, 200))
    out = io.BytesIO()
    kwargs: dict = {}
    if exif is not None:
        kwargs["exif"] = exif
    if comment is not None:
        kwargs["comment"] = comment
    if xmp is not None:
        kwargs["xmp"] = xmp
    image.save(out, "JPEG", **kwargs)
    return out.getvalue()


def exif_with_gps(orientation: int | None = None) -> bytes:
    """GPS の位置情報（架空）を持つ EXIF。"""
    from PIL import Image

    exif = Image.Exif()
    if orientation is not None:
        exif[0x0112] = orientation
    exif[0x010F] = "ExampleCamera"
    gps = exif.get_ifd(0x8825)
    gps[1] = "N"
    gps[2] = (35.0, 41.0, 6.0)
    gps[3] = "E"
    gps[4] = (139.0, 41.0, 30.0)
    return exif.tobytes()


def webp(width: int = 32, height: int = 32) -> bytes:
    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (width, height), (10, 200, 10)).save(out, "WEBP")
    return out.getvalue()
