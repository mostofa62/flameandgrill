"""The customer's invoice for an order, drawn as a PDF on the spot.

The data behind an order is a cash-on-delivery ticket - no tax, no delivery charge, no paid
column - so the document says what was ordered, what it came to, where it was going and when, and
nothing more. It is not stored: the bytes are built from the order every time somebody asks, so a
download a month later still matches the row it was drawn from.

Three constraints shape the code below. ReportLab's standard fonts carry the WinAnsi set only, so
the currency falls back to its code and every string going into a Paragraph is escaped. The page is
A4 with the totals kept inside one sheet, so a normal order prints from a single side. And the
colours are the storefront's own, held to light tints and thin rules because an invoice should not
cost a cartridge to print.
"""

import base64
import re
from decimal import Decimal
from io import BytesIO
from xml.sax.saxutils import escape

from django.contrib.staticfiles import finders
from django.utils import timezone
from django.utils.text import slugify

from PIL import Image as RasterImage
from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import (
    HRFlowable,
    Image,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from .models import SiteSetting

# static/css/style.css, minus the dark header band: paper stays white and only the accents carry
# the ember.
CHARCOAL = colors.HexColor("#17130f")
MUTED = colors.HexColor("#6f655b")
ASH = colors.HexColor("#f4efe7")
RULE = colors.HexColor("#ddd5cb")
EMBER = colors.HexColor("#b93f13")
GOLD = colors.HexColor("#f0b429")

MARGIN = 16 * mm
CONTENT_WIDTH = A4[0] - 2 * MARGIN
LOGO_SIZE = 17 * mm

BASE = ParagraphStyle(
    "base", fontName="Helvetica", fontSize=9.5, leading=13, textColor=CHARCOAL
)
LABEL = ParagraphStyle(
    "label", parent=BASE, fontName="Helvetica-Bold", fontSize=7.5, leading=10,
    textColor=MUTED, spaceAfter=0.5 * mm,
)
VALUE = ParagraphStyle("value", parent=BASE, spaceAfter=2.2 * mm)
NAME = ParagraphStyle(
    "name", parent=BASE, fontName="Helvetica-Bold", fontSize=15, leading=17, textColor=CHARCOAL
)
TAGLINE = ParagraphStyle("tagline", parent=BASE, fontSize=8, leading=11, textColor=MUTED)
DOC_TITLE = ParagraphStyle(
    "doc", parent=BASE, fontName="Helvetica-Bold", fontSize=13, leading=15,
    alignment=TA_RIGHT, textColor=EMBER,
)
META = ParagraphStyle("meta", parent=BASE, fontSize=8.5, leading=11.5, alignment=TA_RIGHT)
HEAD_CELL = ParagraphStyle(
    "head_cell", parent=LABEL, fontSize=7.5, textColor=MUTED, spaceAfter=0
)
HEAD_RIGHT = ParagraphStyle("head_right", parent=HEAD_CELL, alignment=TA_RIGHT)
RIGHT = ParagraphStyle("right", parent=BASE, alignment=TA_RIGHT)
TOTAL_LABEL = ParagraphStyle(
    "total_label", parent=BASE, fontName="Helvetica-Bold", fontSize=10.5, leading=13
)
TOTAL_VALUE = ParagraphStyle(
    "total_value", parent=TOTAL_LABEL, alignment=TA_RIGHT, fontSize=11.5, textColor=EMBER
)
SMALL = ParagraphStyle("small", parent=BASE, fontSize=8, leading=11, textColor=MUTED)

_LOGO_CACHE = {}


def _text(value):
    """Anything going into a Paragraph, with the markup characters taken out first."""
    return escape(str(value if value is not None else ""))


def _paragraph(value, style=BASE):
    return Paragraph(_text(value), style)


def currency_prefix(setting):
    """The symbol in front of every amount, or the currency's code when the fonts lack the symbol."""
    symbol = setting.currency_symbol
    try:
        symbol.encode("cp1252")
    except UnicodeEncodeError:
        return f"{setting.currency} "
    return symbol


def _money(value, prefix):
    return f"{prefix}{Decimal(value):,.2f}"


def _logo():
    """The storefront's mark, taken out of logo.svg and shrunk down for paper.

    The SVG is only a wrapper around one base64 PNG, and ReportLab reads neither SVG nor a stream of
    that size well, so the picture is pulled out, resized once per process and kept. Nothing here
    fails the invoice if the artwork is missing - it simply prints without one.
    """
    if "image" not in _LOGO_CACHE:
        image = None
        path = finders.find("images/logo.svg")
        try:
            with open(path, encoding="utf-8") as handle:
                encoded = re.search(r"base64,([A-Za-z0-9+/=]+)", handle.read()).group(1)
            picture = RasterImage.open(BytesIO(base64.b64decode(encoded)))
            picture.thumbnail((200, 200))
            flat = BytesIO()
            # The mark is 17mm on paper, so 200px is past 300dpi; JPEG keeps the invoice file small
            # enough to mail, which the lossless version of this artwork is not.
            picture.convert("RGB").save(flat, "JPEG", quality=82)
            flat.seek(0)
            image = Image(flat, width=LOGO_SIZE, height=LOGO_SIZE, hAlign="LEFT")
        except (AttributeError, OSError, TypeError, ValueError):
            pass
        _LOGO_CACHE["image"] = image
    return _LOGO_CACHE["image"]


def _block(rows):
    """One of the two labelled columns under the header."""
    flowables = []
    for label, value in rows:
        if not value:
            continue
        flowables.append(_paragraph(label, LABEL))
        flowables.append(_paragraph(value, VALUE))
    return flowables


def _arrival_line(order):
    if order.is_delivery:
        return "Delivery"
    when = order.scheduled_arrival
    if when is None:
        return order.get_fulfillment_method_display()
    return (
        f"{order.get_fulfillment_method_display()} in about {order.arrival_minutes} minutes"
        f" (around {when:%H:%M})"
    )


def _header(order, setting):
    logo = _logo()
    left = [logo, Spacer(1, 2.5 * mm)] if logo else []
    left += [_paragraph(setting.site_name, NAME), Spacer(1, 0.8 * mm), _paragraph(setting.tagline, TAGLINE)]
    right = [
        _paragraph("INVOICE", DOC_TITLE),
        Spacer(1, 2 * mm),
        _paragraph(f"Order {order.reference}", META),
        _paragraph(f"Placed {timezone.localtime(order.created_at):%d %b %Y, %H:%M}", META),
        _paragraph(f"Status {order.get_status_display()}", META),
    ]
    table = Table(
        [[left, right]],
        colWidths=[CONTENT_WIDTH * 0.62, CONTENT_WIDTH * 0.38],
        style=TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0)]),
    )
    return [table, Spacer(1, 3 * mm), HRFlowable(width="100%", thickness=1.4, color=EMBER), Spacer(1, 5 * mm)]


def _parties(order):
    billed = _block(
        [
            ("Billed to", order.full_name),
            ("Phone", order.phone),
            ("Email", order.email),
        ]
    )
    details = _block(
        [
            ("How it goes out", _arrival_line(order)),
            ("Delivery address", order.address if order.is_delivery else ""),
            ("Payment", f"{order.get_payment_method_display()} on "
                        f"{'delivery' if order.is_delivery else 'collection'}"),
            ("Kitchen note", order.note),
        ]
    )
    return Table(
        [[billed, details]],
        colWidths=[CONTENT_WIDTH * 0.5, CONTENT_WIDTH * 0.5],
        style=TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("BACKGROUND", (0, 0), (-1, -1), ASH),
                ("LINEBELOW", (0, 0), (-1, 0), 0.6, RULE),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
                ("LINEAFTER", (0, 0), (0, 0), 0.6, RULE),
            ]
        ),
    )


def _items(order, prefix):
    rows = [
        [
            _paragraph("Dish", HEAD_CELL),
            Paragraph("Qty", HEAD_RIGHT),
            Paragraph("Unit", HEAD_RIGHT),
            Paragraph("Amount", HEAD_RIGHT),
        ]
    ]
    rows += [
        [
            _paragraph(item.food_name),
            Paragraph(str(item.quantity), RIGHT),
            Paragraph(_money(item.unit_price, prefix), RIGHT),
            Paragraph(_money(item.line_total, prefix), RIGHT),
        ]
        for item in order.items.all()
    ]
    return Table(
        rows,
        colWidths=[CONTENT_WIDTH - 76 * mm, 14 * mm, 28 * mm, 34 * mm],
        repeatRows=1,
        style=TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("BACKGROUND", (0, 0), (-1, 0), ASH),
                ("LINEBELOW", (0, 0), (-1, 0), 0.8, EMBER),
                ("LINEBELOW", (0, 1), (-1, -2), 0.4, RULE),
                ("TOPPADDING", (0, 0), (-1, -1), 3.5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
            ]
        ),
    )


def _totals(order, prefix):
    lines = [
        [_paragraph(f"{order.total_quantity} item{'s' if order.total_quantity != 1 else ''} in total", SMALL),
         Paragraph(_money(order.subtotal, prefix), RIGHT)],
        [_paragraph("Total due on " + ("delivery" if order.is_delivery else "collection"), TOTAL_LABEL),
         Paragraph(_money(order.subtotal, prefix), TOTAL_VALUE)],
    ]
    table = Table(lines, colWidths=[CONTENT_WIDTH - 46 * mm, 46 * mm], hAlign="RIGHT")
    table.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, 0), 4),
                ("BOTTOMPADDING", (0, 0), (-1, 0), 4),
                ("TOPPADDING", (0, 1), (-1, 1), 5),
                ("BOTTOMPADDING", (0, 1), (-1, 1), 5),
                ("LINEABOVE", (0, 1), (-1, 1), 0.8, CHARCOAL),
                ("BACKGROUND", (0, 1), (-1, 1), ASH),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )
    return table


def _footnote(order, setting, prefix):
    return [
        Spacer(1, 6 * mm),
        HRFlowable(width="100%", thickness=0.6, color=RULE),
        Spacer(1, 3.5 * mm),
        _paragraph(
            "Nothing is charged online. Pay in cash when the food arrives or at the counter.",
            BASE,
        ),
        Spacer(1, 1.5 * mm),
        _paragraph(f"Hours: {setting.opening_hours}", SMALL),
        _paragraph(
            f"Amount due {_money(order.subtotal, prefix)} · generated "
            f"{timezone.localtime():%d %b %Y, %H:%M}",
            SMALL,
        ),
    ]


def _page_footer(canvas, doc):
    """The sheet's bottom band: a gold hairline, the shop's name and the page number."""
    canvas.saveState()
    canvas.setStrokeColor(GOLD)
    canvas.setLineWidth(0.8)
    canvas.line(MARGIN, 13 * mm, A4[0] - MARGIN, 13 * mm)
    canvas.setFont("Helvetica", 7.5)
    canvas.setFillColor(MUTED)
    canvas.drawString(MARGIN, 9.5 * mm, doc.title.split(" · ")[0])
    canvas.drawRightString(A4[0] - MARGIN, 9.5 * mm, f"Page {canvas.getPageNumber()}")
    canvas.restoreState()


def build_invoice_pdf(order):
    """The A4 bytes for one order."""
    setting = SiteSetting.get_solo()
    prefix = currency_prefix(setting)
    buffer = BytesIO()

    document = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=MARGIN,
        rightMargin=MARGIN,
        topMargin=MARGIN,
        bottomMargin=20 * mm,
        title=f"Invoice {order.reference} · {setting.site_name}",
        author=setting.site_name,
        subject=f"Order {order.reference}",
    )

    story = [
        *_header(order, setting),
        _parties(order),
        Spacer(1, 6 * mm),
        _items(order, prefix),
        Spacer(1, 1 * mm),
        _totals(order, prefix),
        *_footnote(order, setting, prefix),
    ]
    document.build(story, onFirstPage=_page_footer, onLaterPages=_page_footer)
    return buffer.getvalue()


def invoice_filename(order):
    return f"{slugify(SiteSetting.get_solo().site_name)}-invoice-{order.reference}.pdf"
