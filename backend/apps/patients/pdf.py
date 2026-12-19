"""Printable PDF export of one patient's record (PAT-05).

The PDF is a copy for the patient only. It decrypts the medical entries on
demand and lists documents by metadata: it never contains credentials,
hashes, wrapped keys, card tokens or document contents.
"""

from __future__ import annotations

import json
from io import BytesIO
from typing import Any
from xml.sax.saxutils import escape

from django.utils import timezone
from django.utils.translation import gettext
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from apps.patients.models import MedicalEntry
from apps.patients.services import read_entry

#: Margin shared by the content and the page footer.
MARGIN = 18 * mm

#: Grid used by every data table of the document.
GRID = colors.HexColor("#B8C2CC")


def _format(value: Any) -> str:
    """Render a timestamp or a scalar for display, never as markup."""
    if value is None:
        return "-"
    if hasattr(value, "isoformat"):
        if timezone.is_aware(value):
            value = timezone.localtime(value)
        return value.strftime("%Y-%m-%d %H:%M")
    return str(value)


def _styles() -> dict[str, ParagraphStyle]:
    """Build the paragraph styles used across the document."""
    base = getSampleStyleSheet()
    return {
        "title": ParagraphStyle(
            "ApeTitle",
            parent=base["Title"],
            fontSize=18,
            leading=22,
            spaceAfter=4,
        ),
        "subtitle": ParagraphStyle(
            "ApeSubtitle",
            parent=base["Normal"],
            fontSize=9,
            textColor=colors.HexColor("#555555"),
            spaceAfter=14,
        ),
        "heading": ParagraphStyle(
            "ApeHeading",
            parent=base["Heading2"],
            fontSize=13,
            leading=16,
            spaceBefore=10,
            spaceAfter=6,
        ),
        "entry": ParagraphStyle(
            "ApeEntry",
            parent=base["Heading3"],
            fontSize=11,
            leading=14,
            spaceBefore=8,
            spaceAfter=3,
        ),
        "body": ParagraphStyle(
            "ApeBody",
            parent=base["Normal"],
            fontSize=9,
            leading=12,
        ),
        "cell": ParagraphStyle(
            "ApeCell",
            parent=base["Normal"],
            fontSize=8.5,
            leading=11,
        ),
        "cell_bold": ParagraphStyle(
            "ApeCellBold",
            parent=base["Normal"],
            fontName="Helvetica-Bold",
            fontSize=8.5,
            leading=11,
        ),
        "muted": ParagraphStyle(
            "ApeMuted",
            parent=base["Normal"],
            fontSize=8.5,
            leading=11,
            textColor=colors.HexColor("#555555"),
        ),
    }


def _table(rows: list[list[Any]], widths: list[float | None] | None = None) -> Table:
    """Build a bordered table with the shared grid style."""
    table = Table(rows, colWidths=widths, hAlign="LEFT")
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


def _payload_table(payload: dict[str, Any], styles: dict[str, ParagraphStyle]) -> Table:
    """Render one decrypted payload as a key/value table."""
    rows = []
    for key, value in payload.items():
        if isinstance(value, (dict, list)):
            value = json.dumps(value, ensure_ascii=False, sort_keys=True)
        rows.append(
            [
                Paragraph(escape(str(key)), styles["cell_bold"]),
                Paragraph(escape(str(value)), styles["cell"]),
            ]
        )
    if not rows:
        rows.append(
            [
                Paragraph(gettext("Detail"), styles["cell_bold"]),
                Paragraph(gettext("No detail recorded."), styles["cell"]),
            ]
        )
    return _table(rows, widths=[45 * mm, None])


def _entry_story(
    entry: MedicalEntry,
    styles: dict[str, ParagraphStyle],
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
    return [
        Paragraph(escape(str(label)), styles["entry"]),
        Paragraph(
            escape(
                gettext(
                    "Created on %(created)s, updated on %(updated)s. %(validation)s %(status)s."
                )
                % {
                    "created": _format(entry.created_at),
                    "updated": _format(entry.updated_at),
                    "validation": validation,
                    "status": status,
                }
            ),
            styles["muted"],
        ),
        Spacer(1, 3),
        _payload_table(read_entry(entry), styles),
    ]


def _document_story(profile, styles: dict[str, ParagraphStyle]) -> list[Any]:
    """List the patient's documents by metadata only."""
    from apps.documents.models import Document  # local: keep app layers apart
    from apps.documents.services import read_metadata

    documents = Document.objects.filter(patient=profile).order_by("created_at")
    if not documents:
        return [Paragraph(gettext("No document is stored."), styles["muted"])]

    rows = [
        [
            Paragraph(gettext("Name"), styles["cell_bold"]),
            Paragraph(gettext("Type"), styles["cell_bold"]),
            Paragraph(gettext("Size"), styles["cell_bold"]),
            Paragraph(gettext("Added on"), styles["cell_bold"]),
        ]
    ]
    for document in documents:
        metadata = read_metadata(document)
        rows.append(
            [
                Paragraph(escape(metadata["name"]), styles["cell"]),
                Paragraph(escape(metadata["mime"]), styles["cell"]),
                Paragraph(f"{document.size} B", styles["cell"]),
                Paragraph(_format(document.created_at), styles["cell"]),
            ]
        )
    return [_table(rows, widths=[70 * mm, 40 * mm, 25 * mm, None])]


def _share_story(profile, styles: dict[str, ParagraphStyle]) -> list[Any]:
    """Summarise the consented shares granted by the patient."""
    from apps.access.models import ShareGrant  # local: keep app layers apart

    grants = (
        ShareGrant.objects.filter(patient=profile)
        .select_related("doctor__user", "doctor__hospital")
        .order_by("created_at")
    )
    if not grants:
        return [Paragraph(gettext("No share was granted."), styles["muted"])]

    rows = [
        [
            Paragraph(gettext("Doctor"), styles["cell_bold"]),
            Paragraph(gettext("Hospital"), styles["cell_bold"]),
            Paragraph(gettext("Scope"), styles["cell_bold"]),
            Paragraph(gettext("Expires on"), styles["cell_bold"]),
        ]
    ]
    for grant in grants:
        rows.append(
            [
                Paragraph(
                    escape(grant.doctor.user.get_username() if grant.doctor else "-"),
                    styles["cell"],
                ),
                Paragraph(
                    escape(grant.doctor.hospital.name if grant.doctor else "-"),
                    styles["cell"],
                ),
                Paragraph(
                    escape(str(grant.get_scope_display())),
                    styles["cell"],
                ),
                Paragraph(_format(grant.expires_at), styles["cell"]),
            ]
        )
    return [_table(rows, widths=[45 * mm, 50 * mm, 35 * mm, None])]


def _emergency_story(profile, styles: dict[str, ParagraphStyle]) -> list[Any]:
    """Summarise the emergency accesses that concerned the patient."""
    from apps.access.models import EmergencyAccess  # local: keep app layers apart

    accesses = (
        EmergencyAccess.objects.filter(patient=profile)
        .select_related("doctor__user", "doctor__hospital")
        .order_by("started_at")
    )
    if not accesses:
        return [Paragraph(gettext("No emergency access was opened."), styles["muted"])]

    rows = [
        [
            Paragraph(gettext("Doctor"), styles["cell_bold"]),
            Paragraph(gettext("Hospital"), styles["cell_bold"]),
            Paragraph(gettext("Reason"), styles["cell_bold"]),
            Paragraph(gettext("Started on"), styles["cell_bold"]),
            Paragraph(gettext("Ended on"), styles["cell_bold"]),
        ]
    ]
    for access in accesses:
        rows.append(
            [
                Paragraph(escape(access.doctor.user.get_username()), styles["cell"]),
                Paragraph(escape(access.doctor.hospital.name), styles["cell"]),
                Paragraph(escape(str(access.get_reason_display())), styles["cell"]),
                Paragraph(_format(access.started_at), styles["cell"]),
                Paragraph(_format(access.ended_at), styles["cell"]),
            ]
        )
    return [_table(rows, widths=[35 * mm, 45 * mm, 35 * mm, 30 * mm, None])]


def _footer(canvas, document) -> None:
    """Draw the generation date and the page number."""
    canvas.saveState()
    canvas.setFont("Helvetica", 7.5)
    canvas.setFillColor(colors.HexColor("#555555"))
    canvas.drawString(
        MARGIN,
        10 * mm,
        gettext("APE-scours record - generated on %(date)s") % {"date": _format(timezone.now())},
    )
    canvas.drawRightString(
        A4[0] - MARGIN,
        10 * mm,
        gettext("Page %(page)s") % {"page": document.page},
    )
    canvas.restoreState()


def build_patient_pdf(profile) -> bytes:
    """Build the PDF copy of one patient's record."""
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
    styles = _styles()
    user = profile.user

    story: list[Any] = [
        Paragraph(gettext("APE-scours medical record"), styles["title"]),
        Paragraph(
            escape(gettext("Exported on %(date)s") % {"date": _format(timezone.now())}),
            styles["subtitle"],
        ),
        Paragraph(gettext("Account"), styles["heading"]),
        _table(
            [
                [
                    Paragraph(gettext("Username"), styles["cell_bold"]),
                    Paragraph(escape(user.get_username()), styles["cell"]),
                ],
                [
                    Paragraph(gettext("Email"), styles["cell_bold"]),
                    Paragraph(escape(user.email or "-"), styles["cell"]),
                ],
                [
                    Paragraph(gettext("Member since"), styles["cell_bold"]),
                    Paragraph(_format(user.date_joined), styles["cell"]),
                ],
            ],
            widths=[45 * mm, None],
        ),
        Spacer(1, 8),
        Paragraph(gettext("Medical entries"), styles["heading"]),
    ]

    entries = MedicalEntry.objects.filter(patient=profile).order_by(
        "entry_type", "created_at", "id"
    )
    if entries:
        for entry in entries:
            story.extend(_entry_story(entry, styles))
    else:
        story.append(Paragraph(gettext("No entry is recorded."), styles["muted"]))

    story.extend(
        [
            PageBreak(),
            Paragraph(gettext("Documents"), styles["heading"]),
            *_document_story(profile, styles),
            Paragraph(gettext("Consented shares"), styles["heading"]),
            *_share_story(profile, styles),
            Paragraph(gettext("Emergency accesses"), styles["heading"]),
            *_emergency_story(profile, styles),
        ]
    )

    document.build(story, onFirstPage=_footer, onLaterPages=_footer)
    return buffer.getvalue()
