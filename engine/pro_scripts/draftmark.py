"""The "DRAFT: NOT CERTIFIED" marker (M-2).

Anything that leaves the app for a job that has not cleared the delivery gate carries this marker, so an uncleared
transcript can never be mistaken for a final one.  The marker is added to a COPY at download time; the built files
on disk are never touched (delivery copies them as built).
"""
import io

MARK = "DRAFT: NOT CERTIFIED"
TEXT_MARK = "*** %s ***" % MARK
DRAFT_SUFFIX = "_DRAFT"


def draft_name(filename):
    """transcript.docx -> transcript_DRAFT.docx (short: Windows paths are already long)."""
    base, dot, ext = filename.rpartition(".")
    return (base + DRAFT_SUFFIX + dot + ext) if dot else filename + DRAFT_SUFFIX


def mark_lines(lines):
    """Plain-text lines with the marker above and below."""
    return [TEXT_MARK, ""] + list(lines) + ["", TEXT_MARK]


def mark_document(doc):
    """Put the marker at the top of the header of every page of a python-docx Document."""
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.shared import Pt, RGBColor

    def put(header):
        paras = header.paragraphs
        p = paras[0].insert_paragraph_before() if paras else header.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.paragraph_format.space_before = Pt(0)
        p.paragraph_format.space_after = Pt(0)
        p._p.get_or_add_pPr().append(OxmlElement("w:suppressLineNumbers"))
        run = p.add_run(MARK)
        run.bold = True
        run.font.name = "Courier New"
        run.font.size = Pt(10)
        run.font.color.rgb = RGBColor(0xC0, 0x00, 0x00)

    for i, sec in enumerate(doc.sections):
        headers = [sec.header]
        if sec.different_first_page_header_footer:
            headers.append(sec.first_page_header)
        if doc.settings.odd_and_even_pages_header_footer:
            headers.append(sec.even_page_header)
        for h in headers:
            if h.is_linked_to_previous:
                if i != 0:
                    continue                    # it shows the previous section's header, already marked
                h.is_linked_to_previous = False  # the first section had no header of its own
            put(h)
    return doc


def mark_docx_bytes(data):
    import docx
    doc = mark_document(docx.Document(io.BytesIO(data)))
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def _overlay_pdf(width, height):
    """A one-page PDF holding only the marker (top and bottom, red Helvetica-Bold), built by hand so no extra
    library is needed.  It is merged onto each page of the real PDF."""
    size = 10.0
    tw = 0.6 * size * len(MARK)                           # Helvetica-Bold is about 0.6 em per capital letter
    x = max(0.0, (width - tw) / 2.0)
    content = ("BT /FMark %g Tf 0.75 0 0 rg %.2f %.2f Td (%s) Tj ET\n"
               "BT /FMark %g Tf 0.75 0 0 rg %.2f %.2f Td (%s) Tj ET\n"
               % (size, x, height - 22, MARK, size, x, 14, MARK)).encode("ascii")
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        ("<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %.2f %.2f] /Contents 4 0 R "
         "/Resources << /Font << /FMark 5 0 R >> >> >>" % (width, height)).encode("ascii"),
        b"<< /Length %d >>\nstream\n" % len(content) + content + b"endstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>",
    ]
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for i, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    for off in offsets:
        out += b"%010d 00000 n \n" % off
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    return bytes(out)


def mark_pdf_bytes(data):
    from pypdf import PdfReader, PdfWriter
    reader = PdfReader(io.BytesIO(data))
    writer = PdfWriter()
    cache = {}
    for page in reader.pages:
        key = (round(float(page.mediabox.width), 2), round(float(page.mediabox.height), 2))
        if key not in cache:
            cache[key] = PdfReader(io.BytesIO(_overlay_pdf(*key))).pages[0]
        page.merge_page(cache[key])
        writer.add_page(page)
    writer.add_metadata({
        "/Title": MARK,
        "/Subject": MARK,
        "/Producer": "",
        "/Creator": "",
        "/Author": "",
    })
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()
