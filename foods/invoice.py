"""Builds a printable PDF receipt for one order.

Everything is derived from the order row at the moment this runs, so the download stays
honest even if a dish's price or the currency symbol changes later.
"""

from decimal import Decimal
from io import BytesIO

from django.utils import timezone
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from siteconfig.utils import get_site_settings


BRAND = colors.HexColor("#c0392b")
INK = colors.HexColor("#1f1a17")
MUTED = colors.HexColor("#6b6460")
RULE = colors.HexColor("#e5ddd7")
PANEL = colors.HexColor("#faf6f3")


def _money(amount, symbol):
    # A stored total is always two decimals, but a hand-typed one might not be.
    return f"{symbol}{Decimal(amount).quantize(Decimal('0.01'))}"


def build_invoice_pdf(order):
    """Return the finished invoice as bytes, ready to send as a file response."""
    settings = get_site_settings()
    symbol = settings.currency_symbol
    placed = timezone.localtime(order.created_at)

    buffer = BytesIO()
    document = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=20 * mm,
        rightMargin=20 * mm,
        topMargin=18 * mm,
        bottomMargin=18 * mm,
        title=f"Invoice {order.reference}",
        author=settings.site_name,
    )

    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle("InvBrand", parent=styles["Title"], fontSize=20, leading=24, textColor=BRAND, spaceAfter=2))
    styles.add(ParagraphStyle("InvMuted", parent=styles["Normal"], fontSize=9, leading=12, textColor=MUTED))
    styles.add(ParagraphStyle("InvHeading", parent=styles["Normal"], fontSize=11, leading=14, textColor=INK, spaceBefore=2, spaceAfter=4, fontName="Helvetica-Bold"))
    styles.add(ParagraphStyle("InvBody", parent=styles["Normal"], fontSize=10, leading=13, textColor=INK))
    styles.add(ParagraphStyle("InvFoot", parent=styles["Normal"], fontSize=8, leading=11, textColor=MUTED, alignment=1))

    story = [
        Paragraph(settings.site_name, styles["InvBrand"]),
        Paragraph(settings.tagline, styles["InvMuted"]),
        Spacer(1, 6 * mm),
        Paragraph(f"Invoice <b>{order.reference}</b>", styles["InvHeading"]),
        Paragraph(f"Placed {placed:%d %B %Y, %H:%M}", styles["InvMuted"]),
        Spacer(1, 5 * mm),
    ]

    how = order.get_fulfillment_method_display()
    if order.fulfillment_method == "delivery":
        where = order.address or "-"
    else:
        # A pickup or a table is tied to a time, not a street address.
        when = timezone.localtime(order.scheduled_arrival).strftime("%H:%M") if order.scheduled_arrival else "the agreed time"
        where = f"Arriving around {when} ({order.arrival_minutes} min)"

    detail_rows = [
        ["Customer", order.full_name],
        ["Phone", order.phone],
        ["Email", order.email or "-"],
        ["Method", how],
        ["Address / arrival", where],
        ["Payment", f"{order.get_payment_method_display()} ({order.get_payment_status_display()})"],
        ["Status", order.get_status_display()],
    ]
    if order.note:
        detail_rows.append(["Notes", order.note])

    detail = Table([[Paragraph(k, styles["InvMuted"]), Paragraph(str(v), styles["InvBody"])] for k, v in detail_rows], colWidths=[35 * mm, 130 * mm])
    detail.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                ("LINEBELOW", (0, -1), (-1, -1), 0.5, RULE),
            ]
        )
    )
    story.extend([Paragraph("Order details", styles["InvHeading"]), detail, Spacer(1, 5 * mm)])

    rows = [["Dish", "Qty", "Price", "Amount"]]
    for item in order.items.all():
        rows.append([item.food_name, str(item.quantity), _money(item.unit_price, symbol), _money(item.line_total, symbol)])
    rows.append(["", "", "Total", _money(order.subtotal, symbol)])

    items = Table(rows, colWidths=[90 * mm, 15 * mm, 30 * mm, 30 * mm], repeatRows=1)
    items.setStyle(
        TableStyle(
            [
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 9),
                ("TEXTCOLOR", (0, 0), (-1, 0), INK),
                ("BACKGROUND", (0, 0), (-1, 0), PANEL),
                ("LINEBELOW", (0, 0), (-1, 0), 0.75, RULE),
                ("LINEBELOW", (0, 1), (-1, -2), 0.25, RULE),
                ("LINEABOVE", (0, -1), (-1, -1), 0.75, RULE),
                ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
                ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
                ("ALIGN", (0, 0), (0, -1), "LEFT"),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ]
        )
    )
    story.extend([Paragraph("Items", styles["InvHeading"]), items, Spacer(1, 8 * mm)])
    story.append(Paragraph(f"{settings.site_name} - {settings.opening_hours_summary}", styles["InvFoot"]))

    document.build(story)
    return buffer.getvalue()


def invoice_filename(order):
    return f"invoice-{order.reference}.pdf"
