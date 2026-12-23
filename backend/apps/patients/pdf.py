"""Printable PDF documents for patients (PAT-05 record export, PAT-08 card).

The record export is a copy for the patient only. It decrypts the medical
entries on demand and lists documents by metadata: it never contains
credentials, hashes, wrapped keys, card tokens or document contents.
The emergency card PDF carries only the opaque card token and its QR code.
"""

from __future__ import annotations

import json
from functools import partial
from io import BytesIO
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

import arabic_reshaper
from bidi.algorithm import get_display
from django.utils import timezone, translation
from django.utils.translation import gettext
from reportlab.graphics.barcode.qr import QrCodeWidget
from reportlab.graphics.shapes import Drawing
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from apps.accounts.language import language_for
from apps.patients.models import MedicalEntry
from apps.patients.services import read_entry

#: Margin shared by the content and the page footer.
MARGIN = 18 * mm

#: Grid used by every data table of the document.
GRID = colors.HexColor("#B8C2CC")

#: Bundled font used for Arabic, with its font family names.
FONT_DIR = Path(__file__).resolve().parents[2] / "assets" / "fonts"
ARABIC_REGULAR = "Amiri"
ARABIC_BOLD = "Amiri-Bold"

#: Side of the vector QR code printed on the emergency card.
CARD_QR_SIZE = 50 * mm


def _register_arabic_fonts() -> None:
    """Register the bundled Arabic font once per process."""
    registered = set(pdfmetrics.getRegisteredFontNames())
    fonts = {
        ARABIC_REGULAR: "Amiri-Regular.ttf",
        ARABIC_BOLD: "Amiri-Bold.ttf",
    }
    for name, filename in fonts.items():
        if name not in registered:
            pdfmetrics.registerFont(TTFont(name, str(FONT_DIR / filename)))


def _shape(text: str, rtl: bool) -> str:
    """Return text in visual order, shaping Arabic letters when needed."""
    if not rtl:
        return text
    return get_display(arabic_reshaper.reshape(text), base_dir="R")


def _markup(text: str, rtl: bool) -> str:
    """Shape and escape a value for ReportLab paragraph markup."""
    return escape(_shape(text, rtl))


def _format(value: Any) -> str:
    """Render a timestamp or a scalar for display, never as markup."""
    if value is None:
        return "-"
    if hasattr(value, "isoformat"):
        if timezone.is_aware(value):
            value = timezone.localtime(value)
        return value.strftime("%Y-%m-%d %H:%M")
    return str(value)


def _styles(rtl: bool) -> dict[str, ParagraphStyle]:
    """Build the paragraph styles used across the document."""
    base = getSampleStyleSheet()
    regular = ARABIC_REGULAR if rtl else "Helvetica"
    bold = ARABIC_BOLD if rtl else "Helvetica-Bold"

    def style(name: str, parent: str, font: str, **options: Any) -> ParagraphStyle:
        """Create one style with the font matching the document language."""
        if rtl:
            options["alignment"] = TA_RIGHT
        return ParagraphStyle(name, parent=base[parent], fontName=font, **options)

    return {
        "title": style(
            "ApeTitle",
            "Title",
            bold,
            fontSize=18,
            leading=22,
            spaceAfter=4,
        ),
        "subtitle": style(
            "ApeSubtitle",
            "Normal",
            regular,
            fontSize=9,
            textColor=colors.HexColor("#555555"),
            spaceAfter=14,
        ),
        "heading": style(
            "ApeHeading",
            "Heading2",
            bold,
            fontSize=13,
            leading=16,
            spaceBefore=10,
            spaceAfter=6,
        ),
        "entry": style(
            "ApeEntry",
            "Heading3",
            bold,
            fontSize=11,
            leading=14,
            spaceBefore=8,
            spaceAfter=3,
        ),
        "body": style(
            "ApeBody",
            "Normal",
            regular,
            fontSize=9,
            leading=12,
        ),
        "cell": style(
            "ApeCell",
            "Normal",
            regular,
            fontSize=8.5,
            leading=11,
        ),
        "cell_bold": style(
            "ApeCellBold",
            "Normal",
            bold,
            fontSize=8.5,
            leading=11,
        ),
        "muted": style(
            "ApeMuted",
            "Normal",
            regular,
            fontSize=8.5,
            leading=11,
            textColor=colors.HexColor("#555555"),
        ),
        "token": ParagraphStyle(
            "ApeCardToken",
            parent=base["Normal"],
            fontName="Courier-Bold",
            fontSize=10,
            leading=14,
            alignment=TA_CENTER,
        ),
    }


def _table(
    rows: list[list[Any]],
    widths: list[float | None] | None = None,
    rtl: bool = False,
) -> Table:
    """Build a bordered table, mirrored from right to left in Arabic."""
    if rtl:
        rows = [list(reversed(row)) for row in rows]
        if widths is not None:
            widths = list(reversed(widths))
    table = Table(rows, colWidths=widths, hAlign="RIGHT" if rtl else "LEFT")
    table.setStyle(
        TableStyle(
            [
                ("GRID", (0, 0), (-1, -1), 0.4, GRID),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 4),
                ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
            ]
        )
    )
    return table


def _payload_table(
    payload: dict[str, Any],
    styles: dict[str, ParagraphStyle],
    rtl: bool,
) -> Table:
    """Render one decrypted payload as a key/value table."""
    rows = []
    for key, value in payload.items():
        if isinstance(value, (dict, list)):
            value = json.dumps(value, ensure_ascii=False, sort_keys=True)
        rows.append(
            [
                Paragraph(_markup(str(key), rtl), styles["cell_bold"]),
                Paragraph(_markup(str(value), rtl), styles["cell"]),
            ]
        )
    if not rows:
        rows.append(
            [
                Paragraph(_markup(gettext("Detail"), rtl), styles["cell_bold"]),
                Paragraph(_markup(gettext("No detail recorded."), rtl), styles["cell"]),
            ]
        )
    return _table(rows, widths=[45 * mm, None], rtl=rtl)


def _entry_story(
    entry: MedicalEntry,
    styles: dict[str, ParagraphStyle],
    rtl: bool,
) -> list[Any]:
    """Describe one entry: its type, its status and its decrypted payload."""
    label = entry.get_entry_type_display()
    if entry.validation_status == MedicalEntry.Validation.VALIDATED:
        validation = gettext("Validated by %(doctor)s (%(hospital)s) on %(date)s.") % {
            "doctor": entry.validated_by_name or "-",
            "hospital": entry.validated_hospital_name or "-",
            "date": _format(entry.validated_at),
        }
    else:
        validation = gettext("Declared by the patient.")
    status = (
        gettext("Included in the emergency sheet")
        if entry.include_in_emergency
        else gettext("Not included in the emergency sheet")
    )
    summary = gettext(
        "Created on %(created)s, updated on %(updated)s. %(validation)s %(status)s."
    ) % {
        "created": _format(entry.created_at),
        "updated": _format(entry.updated_at),
        "validation": validation,
        "status": status,
    }
    return [
        Paragraph(_markup(str(label), rtl), styles["entry"]),
        Paragraph(_markup(summary, rtl), styles["muted"]),
        Spacer(1, 3),
        _payload_table(read_entry(entry), styles, rtl),
    ]


def _document_story(
    profile,
    styles: dict[str, ParagraphStyle],
    rtl: bool,
) -> list[Any]:
    """List the patient's documents by metadata only."""
    from apps.documents.models import Document  # local: keep app layers apart
    from apps.documents.services import read_metadata

    documents = Document.objects.filter(patient=profile).order_by("created_at")
    if not documents:
        return [
            Paragraph(_markup(gettext("No document is stored."), rtl), styles["muted"]),
        ]

    rows = [
        [
            Paragraph(_markup(gettext("Name"), rtl), styles["cell_bold"]),
            Paragraph(_markup(gettext("Type"), rtl), styles["cell_bold"]),
            Paragraph(_markup(gettext("Size"), rtl), styles["cell_bold"]),
            Paragraph(_markup(gettext("Added on"), rtl), styles["cell_bold"]),
        ]
    ]
    for document in documents:
        metadata = read_metadata(document)
        rows.append(
            [
                Paragraph(_markup(metadata["name"], rtl), styles["cell"]),
                Paragraph(_markup(metadata["mime"], rtl), styles["cell"]),
                Paragraph(_markup(f"{document.size} B", rtl), styles["cell"]),
                Paragraph(_markup(_format(document.created_at), rtl), styles["cell"]),
            ]
        )
    return [_table(rows, widths=[70 * mm, 40 * mm, 25 * mm, None], rtl=rtl)]


def _share_story(
    profile,
    styles: dict[str, ParagraphStyle],
    rtl: bool,
) -> list[Any]:
    """Summarise the consented shares granted by the patient."""
    from apps.access.models import ShareGrant  # local: keep app layers apart

    grants = (
        ShareGrant.objects.filter(patient=profile)
        .select_related("doctor__user", "doctor__hospital")
        .order_by("created_at")
    )
    if not grants:
        return [
            Paragraph(_markup(gettext("No share was granted."), rtl), styles["muted"]),
        ]

    rows = [
        [
            Paragraph(_markup(gettext("Doctor"), rtl), styles["cell_bold"]),
            Paragraph(_markup(gettext("Hospital"), rtl), styles["cell_bold"]),
            Paragraph(_markup(gettext("Scope"), rtl), styles["cell_bold"]),
            Paragraph(_markup(gettext("Expires on"), rtl), styles["cell_bold"]),
        ]
    ]
    for grant in grants:
        rows.append(
            [
                Paragraph(
                    _markup(grant.doctor.user.get_username() if grant.doctor else "-", rtl),
                    styles["cell"],
                ),
                Paragraph(
                    _markup(grant.doctor.hospital.name if grant.doctor else "-", rtl),
                    styles["cell"],
                ),
                Paragraph(
                    _markup(str(grant.get_scope_display()), rtl),
                    styles["cell"],
                ),
                Paragraph(_markup(_format(grant.expires_at), rtl), styles["cell"]),
            ]
        )
    return [_table(rows, widths=[45 * mm, 50 * mm, 35 * mm, None], rtl=rtl)]


def _emergency_story(
    profile,
    styles: dict[str, ParagraphStyle],
    rtl: bool,
) -> list[Any]:
    """Summarise the emergency accesses that concerned the patient."""
    from apps.access.models import EmergencyAccess  # local: keep app layers apart

    accesses = (
        EmergencyAccess.objects.filter(patient=profile)
        .select_related("doctor__user", "doctor__hospital")
        .order_by("started_at")
    )
    if not accesses:
        return [
            Paragraph(
                _markup(gettext("No emergency access was opened."), rtl),
                styles["muted"],
            ),
        ]

    rows = [
        [
            Paragraph(_markup(gettext("Doctor"), rtl), styles["cell_bold"]),
            Paragraph(_markup(gettext("Hospital"), rtl), styles["cell_bold"]),
            Paragraph(_markup(gettext("Reason"), rtl), styles["cell_bold"]),
            Paragraph(_markup(gettext("Started on"), rtl), styles["cell_bold"]),
            Paragraph(_markup(gettext("Ended on"), rtl), styles["cell_bold"]),
        ]
    ]
    for access in accesses:
        rows.append(
            [
                Paragraph(_markup(access.doctor.user.get_username(), rtl), styles["cell"]),
                Paragraph(_markup(access.doctor.hospital.name, rtl), styles["cell"]),
                Paragraph(_markup(str(access.get_reason_display()), rtl), styles["cell"]),
                Paragraph(_markup(_format(access.started_at), rtl), styles["cell"]),
                Paragraph(_markup(_format(access.ended_at), rtl), styles["cell"]),
            ]
        )
    return [_table(rows, widths=[35 * mm, 45 * mm, 35 * mm, 30 * mm, None], rtl=rtl)]


def _footer(canvas, document, rtl: bool = False) -> None:
    """Draw the generation date and the page number."""
    canvas.saveState()
    canvas.setFont(ARABIC_REGULAR if rtl else "Helvetica", 7.5)
    canvas.setFillColor(colors.HexColor("#555555"))
    generated = _shape(
        gettext("APE-scours record - generated on %(date)s") % {"date": _format(timezone.now())},
        rtl,
    )
    page = _shape(gettext("Page %(page)s") % {"page": document.page}, rtl)
    if rtl:
        canvas.drawRightString(A4[0] - MARGIN, 10 * mm, generated)
        canvas.drawString(MARGIN, 10 * mm, page)
    else:
        canvas.drawString(MARGIN, 10 * mm, generated)
        canvas.drawRightString(A4[0] - MARGIN, 10 * mm, page)
    canvas.restoreState()


def _qr_drawing(value: str, size: float) -> Drawing:
    """Render one value as a vector QR code, without any raster image."""
    widget = QrCodeWidget(value)
    x1, y1, x2, y2 = widget.getBounds()
    width = x2 - x1
    height = y2 - y1
    drawing = Drawing(size, size, transform=[size / width, 0, 0, size / height, 0, 0])
    drawing.add(widget)
    return drawing


def build_emergency_card_pdf(card) -> bytes:
    """Build the printable emergency card: QR code and opaque identifier only."""
    language = language_for(card.patient.user)
    rtl = language == "ar"
    if rtl:
        _register_arabic_fonts()

    with translation.override(language):
        buffer = BytesIO()
        document = SimpleDocTemplate(
            buffer,
            pagesize=A4,
            leftMargin=MARGIN,
            rightMargin=MARGIN,
            topMargin=MARGIN,
            bottomMargin=MARGIN,
            title=gettext("APE-scours emergency card"),
            author="APE-scours",
            pageCompression=0,
        )
        styles = _styles(rtl)
        content: list[Any] = [
            Paragraph(
                _markup(gettext("APE-scours emergency card"), rtl),
                styles["title"],
            ),
            Paragraph(
                _markup(gettext("This card contains no medical data."), rtl),
                styles["subtitle"],
            ),
            _qr_drawing(card.token, CARD_QR_SIZE),
            Spacer(1, 6),
            Paragraph(_markup(gettext("Card identifier"), rtl), styles["cell_bold"]),
            Paragraph(escape(card.token), styles["token"]),
            Spacer(1, 8),
            Paragraph(
                _markup(
                    gettext(
                        "In an emergency, an authorised doctor scans this QR code or "
                        "enters the identifier above to open your emergency sheet. "
                        "Regenerating the card immediately invalidates this document."
                    ),
                    rtl,
                ),
                styles["body"],
            ),
        ]
        card_table = Table([[content]], colWidths=[115 * mm], hAlign="CENTER")
        card_table.setStyle(
            TableStyle(
                [
                    ("BOX", (0, 0), (-1, -1), 1.0, GRID),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 12),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 12),
                    ("TOPPADDING", (0, 0), (-1, -1), 14),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 14),
                ]
            )
        )
        document.build([Spacer(1, 20 * mm), card_table])
        return buffer.getvalue()


def build_patient_pdf(profile) -> bytes:
    """Build the PDF copy of one patient's record in the account language."""
    language = language_for(profile.user)
    rtl = language == "ar"
    if rtl:
        _register_arabic_fonts()

    with translation.override(language):
        buffer = BytesIO()
        document = SimpleDocTemplate(
            buffer,
            pagesize=A4,
            leftMargin=MARGIN,
            rightMargin=MARGIN,
            topMargin=MARGIN,
            bottomMargin=MARGIN,
            title=gettext("APE-scours medical record"),
            author="APE-scours",
            pageCompression=0,
        )
        styles = _styles(rtl)
        user = profile.user

        story: list[Any] = [
            Paragraph(_markup(gettext("APE-scours medical record"), rtl), styles["title"]),
            Paragraph(
                _markup(
                    gettext("Exported on %(date)s") % {"date": _format(timezone.now())},
                    rtl,
                ),
                styles["subtitle"],
            ),
            Paragraph(_markup(gettext("Account"), rtl), styles["heading"]),
            _table(
                [
                    [
                        Paragraph(_markup(gettext("Username"), rtl), styles["cell_bold"]),
                        Paragraph(_markup(user.get_username(), rtl), styles["cell"]),
                    ],
                    [
                        Paragraph(_markup(gettext("Email"), rtl), styles["cell_bold"]),
                        Paragraph(_markup(user.email or "-", rtl), styles["cell"]),
                    ],
                    [
                        Paragraph(_markup(gettext("Member since"), rtl), styles["cell_bold"]),
                        Paragraph(_markup(_format(user.date_joined), rtl), styles["cell"]),
                    ],
                ],
                widths=[45 * mm, None],
                rtl=rtl,
            ),
            Spacer(1, 8),
            Paragraph(_markup(gettext("Medical entries"), rtl), styles["heading"]),
        ]

        entries = MedicalEntry.objects.filter(patient=profile).order_by(
            "entry_type", "created_at", "id"
        )
        if entries:
            for entry in entries:
                story.extend(_entry_story(entry, styles, rtl))
        else:
            story.append(Paragraph(_markup(gettext("No entry is recorded."), rtl), styles["muted"]))

        story.extend(
            [
                PageBreak(),
                Paragraph(_markup(gettext("Documents"), rtl), styles["heading"]),
                *_document_story(profile, styles, rtl),
                Paragraph(_markup(gettext("Consented shares"), rtl), styles["heading"]),
                *_share_story(profile, styles, rtl),
                Paragraph(_markup(gettext("Emergency accesses"), rtl), styles["heading"]),
                *_emergency_story(profile, styles, rtl),
            ]
        )

        on_page = partial(_footer, rtl=rtl)
        document.build(story, onFirstPage=on_page, onLaterPages=on_page)
        return buffer.getvalue()
