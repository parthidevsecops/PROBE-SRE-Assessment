"""Privacy-first PROBE SRE PDF/PPTX report generation.

Only validated metric labels, numeric scores, percentages and principle scores
from assessment_parser are rendered. Questionnaire selections, reasoning text,
additional free text and workbook identifiers are never exported or sent to an LLM.
"""
from __future__ import annotations
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pptx import Presentation
from pptx.util import Inches, Pt
from pptx.dml.color import RGBColor
from pptx.enum.text import PP_ALIGN
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT, TA_CENTER
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import mm
import tempfile
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, PageBreak, KeepTogether, Image as RLImage

from .assessment_parser import parse_workbook
from .pii_privacy_eval import get_pii_evaluator

logger = logging.getLogger(__name__)
NAVY = RGBColor(23, 54, 93); BLUE = RGBColor(48, 104, 160)
TEAL = RGBColor(37, 132, 137); GREEN = RGBColor(47, 107, 79)
AMBER = RGBColor(176, 120, 34); RED = RGBColor(166, 61, 64)
WHITE = RGBColor(255,255,255); PALE = RGBColor(245,247,250); GREY = RGBColor(75,85,99)

CATEGORY_ORDER = ["Foundational", "Operational", "Outcomes and scores", "SRE tech parameters", "Fault and resilience"]


def _safe_text(value: Any, evaluator) -> str:
    text = str(value or "").strip()
    scan, _ = evaluator.sanitize_text(text, stage="report_export")
    if scan.unresolved:
        raise RuntimeError("Report export blocked: PII could not be safely removed from a report label.")
    # Never export redaction tokens: omit a label that contained detected PII.
    if "[REDACTED_" in scan.text:
        return "Restricted metric label"
    return scan.text


def build_report_context(workbook_path: str | Path, requested_categories: list[str] | None = None) -> dict:
    evaluator = get_pii_evaluator()
    if not evaluator.ready:
        raise RuntimeError("Report generation is on hold because the SKILL.md PII privacy evaluator is not ready.")
    model = parse_workbook(workbook_path)
    categories: dict[str, list[dict]] = {c: [] for c in CATEGORY_ORDER}
    for score in model.get("scores", []):
        name = _safe_text(score.get("name"), evaluator)
        category = _safe_text(score.get("category"), evaluator)
        if category not in categories:
            categories[category] = []
        value = score.get("value")
        pct = score.get("pct_score")
        pct_value = float(pct) if isinstance(pct, (int, float)) else None
        categories[category].append({
            "name": name,
            "category": category,
            "value": float(value) if isinstance(value, (int,float)) else None,
            "score_10": round(pct_value / 10.0, 2) if pct_value is not None else None,
            "pct_score": pct_value,
        })
    principles = []
    for item in model.get("principle_scores", []):
        principles.append({
            "name": _safe_text(item.get("principle"), evaluator),
            # Normalize the source 0–7 score to the requested 0–10 display scale.
            "value": float(item["value"]) if isinstance(item.get("value"), (int,float)) else None,
            "score_10": round(float(item["value"]) / 7.0 * 10.0, 2)
                if isinstance(item.get("value"), (int,float)) else None,
            "pct_score": round(float(item["value"]) / 7.0 * 100.0, 1)
                if isinstance(item.get("value"), (int,float)) else None,
        })
    if requested_categories:
        categories = {k: v for k, v in categories.items() if k in requested_categories}
    all_rows = [row for rows in categories.values() for row in rows]
    scored = [r for r in all_rows if r["value"] is not None]
    return {
        "categories": categories,
        "principles": principles,
        "metric_count": len(all_rows),
        "scored_count": len(scored),
        "unscored_count": len(all_rows)-len(scored),
        "generated_at": datetime.now(timezone.utc).strftime("%d %b %Y, %H:%M UTC"),
    }


def _add_text(slide, x, y, w, h, text, size=12, color=GREY, bold=False, align=None):
    shape = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    tf = shape.text_frame; tf.word_wrap = True
    p = tf.paragraphs[0]; p.text = str(text)
    p.font.name = "Aptos"; p.font.size = Pt(size); p.font.bold = bold; p.font.color.rgb = color
    if align is not None: p.alignment = align
    return shape


def _rect(slide, x,y,w,h, fill, line=None, radius=False):
    shape = slide.shapes.add_shape(5 if radius else 1, Inches(x), Inches(y), Inches(w), Inches(h))
    shape.fill.solid(); shape.fill.fore_color.rgb = fill
    shape.line.color.rgb = line or fill
    return shape


def _header(slide, title, subtitle="Validated assessment measurements"):
    _add_text(slide,.55,.25,12.2,.5,title,22,NAVY,True)
    _add_text(slide,.58,.78,12,.3,subtitle,9,GREY)
    _rect(slide,.58,1.12,12.1,.025,BLUE)


def _metric_card(slide, x, y, w, label, value, unit=""):
    _rect(slide,x,y,w,1.05,PALE,RGBColor(222,230,238),True)
    _add_text(slide,x+.13,y+.12,w-.26,.28,label,9,GREY,True)
    _add_text(slide,x+.13,y+.42,w-.26,.43,f"{value}{unit}",21,NAVY,True)


def _chart_png(labels, values, title: str, out_path: Path, *, xlim=(0, 100)) -> Path:
    """Create a clean, presentation-ready horizontal bar chart as a PNG."""
    fig_h = max(2.2, 0.48 * max(1, len(labels)) + 0.9)
    fig, ax = plt.subplots(figsize=(10, fig_h), dpi=180)
    y = list(range(len(labels)))
    safe_values = [0 if v is None else max(0, min(100, float(v))) for v in values]
    ax.barh(y, [100] * len(labels), color="#E9EEF4", height=0.52)
    ax.barh(y, safe_values, color="#238A8D", height=0.52)
    ax.set_yticks(y, labels)
    ax.invert_yaxis(); ax.set_xlim(*xlim)
    ax.set_xlabel("Readiness (%)", color="#526174", fontsize=9)
    ax.set_title(title, loc="left", color="#17365D", fontsize=14, fontweight="bold", pad=14)
    ax.grid(axis="x", color="#DCE4EC", linewidth=0.7); ax.set_axisbelow(True)
    ax.spines[["top", "right", "left"]].set_visible(False)
    ax.spines["bottom"].set_color("#DCE4EC")
    ax.tick_params(axis="y", length=0, labelsize=9, colors="#344256")
    ax.tick_params(axis="x", labelsize=8, colors="#667085")
    for yi, val in zip(y, values):
        label = "Not measured" if val is None else f"{float(val):.1f}%"
        xpos = 2 if val is None else min(96, max(2, float(val)))
        ax.text(xpos, yi, label, va="center", ha="left", fontsize=8,
                color="#344256" if val is None else "#FFFFFF", fontweight="bold")
    fig.patch.set_facecolor("white"); ax.set_facecolor("white")
    fig.tight_layout(pad=1.4)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return out_path


def _make_visuals(context: dict, root: Path) -> dict[str, Path]:
    visual_dir = root / ".probe_report_visuals"
    visual_dir.mkdir(parents=True, exist_ok=True)
    principles = context["principles"]
    pchart = _chart_png(
        [p["name"] for p in principles], [p["pct_score"] for p in principles],
        "SRE principle readiness", visual_dir / "principle_readiness.png") if principles else None
    category_charts = {}
    for idx, (category, rows) in enumerate(context["categories"].items()):
        if rows:
            category_charts[category] = _chart_png(
                [r["name"] for r in rows], [r["pct_score"] for r in rows],
                f"{category} — metric readiness", visual_dir / f"category_{idx}.png")
    return {"principles": pchart, "categories": category_charts}

def render_pptx(context: dict, out_path: str | Path) -> Path:
    prs=Presentation(); prs.slide_width=Inches(13.333); prs.slide_height=Inches(7.5)
    props = prs.core_properties
    props.title = "PROBE SRE Readiness Report"
    props.subject = "Metrics-only assessment report"
    props.author = "PROBE SRE"
    props.keywords = "PROBE, SRE, readiness, metrics"
    props.comments = "Contains validated assessment metrics only."
    visuals = _make_visuals(context, Path(out_path).parent)
    # Cover
    slide=prs.slides.add_slide(prs.slide_layouts[6]); _rect(slide,0,0,13.333,7.5,NAVY)
    _add_text(slide,.85,2.15,11.7,1.0,"PROBE SRE READINESS REPORT",29,WHITE,True)
    _add_text(slide,.9,3.18,10.8,.55,"Assessment measurements and readiness indicators",16,RGBColor(210,222,238))
    _add_text(slide,.9,6.65,10,.3,f"Generated {context['generated_at']}  |  Metrics-only export",9,RGBColor(210,222,238))
    # Executive dashboard
    slide=prs.slides.add_slide(prs.slide_layouts[6]); _header(slide,"Executive SRE dashboard")
    _metric_card(slide,.65,1.48,2.85,"METRIC PARAMETERS",context['metric_count'])
    _metric_card(slide,3.75,1.48,2.85,"SCORED PARAMETERS",context['scored_count'])
    _metric_card(slide,6.85,1.48,2.85,"NOT SCORED",context['unscored_count'])
    _metric_card(slide,9.95,1.48,2.7,"PRINCIPLES",len(context['principles']))
    _add_text(slide,.7,2.9,11.8,.35,"Principle scores (out of 10) | Readiness (%)",15,NAVY,True)
    if visuals["principles"]:
        slide.shapes.add_picture(str(visuals["principles"]), Inches(.72), Inches(3.25), width=Inches(11.8), height=Inches(3.55))
    # Category sections with visual score cards and compact table
    for category in CATEGORY_ORDER:
        rows=context['categories'].get(category,[])
        if not rows: continue
        slide=prs.slides.add_slide(prs.slide_layouts[6]); _header(slide,category)
        scored=[r for r in rows if r['pct_score'] is not None]
        if scored:
            avg=sum(r['pct_score'] for r in scored)/len(scored)
            _metric_card(slide,.65,1.4,2.5,"SCORED METRICS",len(scored))
            avg_10 = avg / 10.0
            _metric_card(slide,3.4,1.4,2.5,"AVERAGE SCORE (/10)",f"{avg_10:.2f}")
            _metric_card(slide,6.15,1.4,2.5,"NOT SCORED",len(rows)-len(scored))
        chart_path = visuals["categories"].get(category)
        if chart_path:
            slide.shapes.add_picture(str(chart_path), Inches(.68), Inches(2.45), width=Inches(11.9), height=Inches(2.15))
        data=[["Measurement", "Score (/10)", "Readiness"]]
        for r in rows:
            data.append([r['name'], "Not measured" if r['score_10'] is None else f"{r['score_10']:.2f} / 10", "—" if r['pct_score'] is None else f"{r['pct_score']:.1f}%"])
        table=slide.shapes.add_table(len(data),3, Inches(.65), Inches(4.65 if scored else 1.55), Inches(12), Inches(min(2.25,.30*len(data)))).table
        table.columns[0].width= Inches(7.3); table.columns[1].width= Inches(2.2); table.columns[2].width= Inches(2.5)
        for ri,row in enumerate(data):
            for ci,val in enumerate(row):
                cell=table.cell(ri,ci); cell.text=str(val)
                cell.fill.solid(); cell.fill.fore_color.rgb=NAVY if ri==0 else (PALE if ri%2 else WHITE)
                for p in cell.text_frame.paragraphs:
                    p.font.name="Aptos"; p.font.size=Pt(10 if ri else 11); p.font.bold=(ri==0 or ci==2); p.font.color.rgb=WHITE if ri==0 else GREY
    # Method / privacy note
    slide=prs.slides.add_slide(prs.slide_layouts[6]); _header(slide,"Report scope and privacy")
    notes=["Values are sourced from the PROBE assessment workbook scoring model.","No questionnaire selections, free-text reasoning, customer identifiers or credentials are included.","No LLM-generated narrative is used in this metrics-only export.","Not measured means the workbook did not provide a scored value; no estimate is substituted.","Scores are normalized to a 10-point display scale; readiness percentages are equivalent normalized values."]
    y=1.65
    for note in notes:
        _add_text(slide,.95,y,11.4,.48,"•  "+note,13,GREY); y+=.78
    out=Path(out_path); out.parent.mkdir(parents=True,exist_ok=True); prs.save(out); return out


def render_pdf(context: dict, out_path: str | Path) -> Path:
    out=Path(out_path); out.parent.mkdir(parents=True,exist_ok=True)
    styles=getSampleStyleSheet()
    styles.add(ParagraphStyle(name="ProbeTitle",parent=styles['Title'],fontName="Helvetica-Bold",fontSize=22,textColor=colors.HexColor('#17365D'),spaceAfter=8))
    styles.add(ParagraphStyle(name="ProbeH",parent=styles['Heading2'],fontName="Helvetica-Bold",fontSize=15,textColor=colors.HexColor('#17365D'),spaceBefore=8,spaceAfter=7))
    styles.add(ParagraphStyle(name="ProbeBody",parent=styles['BodyText'],fontName="Helvetica",fontSize=9,leading=13,textColor=colors.HexColor('#4B5563')))
    visuals = _make_visuals(context, out.parent)
    doc=SimpleDocTemplate(str(out),pagesize=landscape(A4),rightMargin=15*mm,leftMargin=15*mm,topMargin=14*mm,bottomMargin=14*mm, title="PROBE SRE Readiness Report", author="PROBE SRE", subject="Metrics-only assessment report")
    story=[Spacer(1,28*mm),Paragraph("PROBE SRE READINESS REPORT",styles['ProbeTitle']),Paragraph("Assessment measurements and readiness indicators",styles['ProbeH']),Spacer(1,8*mm)]
    summary=[["Metric parameters",str(context['metric_count']),"Scored",str(context['scored_count']),"Not scored",str(context['unscored_count'])]]
    t=Table(summary,colWidths=[36*mm,18*mm,22*mm,18*mm,25*mm,18*mm]); t.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,-1),colors.HexColor('#EAF0F6')),('TEXTCOLOR',(0,0),(-1,-1),colors.HexColor('#17365D')),('FONTNAME',(0,0),(-1,-1),'Helvetica-Bold'),('FONTSIZE',(0,0),(-1,-1),10),('BOX',(0,0),(-1,-1),.5,colors.HexColor('#DDE5ED')),('PADDING',(0,0),(-1,-1),9)])); story += [t,Spacer(1,8*mm),Paragraph("Principle scores (out of 10) | Readiness (%)",styles['ProbeH'])]
    if visuals["principles"]:
        story += [RLImage(str(visuals["principles"]), width=250*mm, height=75*mm), Spacer(1,4*mm)]
    pdata=[["Principle","Score (out of 10)"]]+[[p['name'],"Not measured" if p['score_10'] is None else f"{p['score_10']:.2f} / 10"] for p in context['principles']]
    pt=Table(pdata,colWidths=[100*mm,40*mm]); pt.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,0),colors.HexColor('#17365D')),('TEXTCOLOR',(0,0),(-1,0),colors.white),('FONTNAME',(0,0),(-1,0),'Helvetica-Bold'),('ROWBACKGROUNDS',(0,1),(-1,-1),[colors.white,colors.HexColor('#F5F7FA')]),('GRID',(0,0),(-1,-1),.35,colors.HexColor('#DDE5ED')),('PADDING',(0,0),(-1,-1),7)])); story += [pt,PageBreak()]
    for category in CATEGORY_ORDER:
        rows=context['categories'].get(category,[])
        if not rows: continue
        story.append(Paragraph(category,styles['ProbeTitle']))
        data=[["Measurement","Score (out of 10)","Readiness"]]
        for r in rows: data.append([r['name'],"Not measured" if r['score_10'] is None else f"{r['score_10']:.2f} / 10","—" if r['pct_score'] is None else f"{r['pct_score']:.1f}%"])
        chart_path = visuals["categories"].get(category)
        if chart_path:
            story.append(RLImage(str(chart_path), width=250*mm, height=min(105*mm, max(45*mm, 12*mm*len(rows)))))
        tab=Table(data,colWidths=[170*mm,35*mm,35*mm],repeatRows=1)
        tab.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,0),colors.HexColor('#17365D')),('TEXTCOLOR',(0,0),(-1,0),colors.white),('FONTNAME',(0,0),(-1,0),'Helvetica-Bold'),('ROWBACKGROUNDS',(0,1),(-1,-1),[colors.white,colors.HexColor('#F5F7FA')]),('GRID',(0,0),(-1,-1),.35,colors.HexColor('#DDE5ED')),('VALIGN',(0,0),(-1,-1),'MIDDLE'),('PADDING',(0,0),(-1,-1),6)]))
        story += [tab,Spacer(1,7*mm)]
    story += [PageBreak(),Paragraph("Report scope and privacy",styles['ProbeTitle'])]
    for line in ["Values are sourced from the PROBE assessment workbook scoring model.","Questionnaire selections, free-text reasoning, customer identifiers and credentials are excluded.","No LLM-generated narrative is used in this metrics-only export.","Not measured means the workbook did not provide a scored value; no estimate is substituted.","Scores are normalized to a 10-point display scale; readiness percentages are equivalent normalized values."]:
        story.append(Paragraph("•  "+line,styles['ProbeBody'])); story.append(Spacer(1,3*mm))
    doc.build(story); return out


def select_report_categories(user_prompt: str) -> list[str] | None:
    """Map user-requested report topics to workbook categories.

    None means the complete available assessment should be included. The
    mapping only selects existing categories; it never creates metrics.
    """
    q = (user_prompt or "").lower()
    mapping = {
        "Foundational": ("foundational", "foundation", "baseline"),
        "Operational": ("operational", "operations", "service operations"),
        "Outcomes and scores": ("outcomes", "outcome", "service impact", "business impact"),
        "SRE tech parameters": ("sre tech", "technical parameters", "observability", "monitoring"),
        "Fault and resilience": ("fault", "fault tolerance", "failure management", "resilience", "recovery", "reliability engineering"),
    }
    requested = [category for category, terms in mapping.items() if any(term in q for term in terms)]
    # If no category scope is clearly stated, provide the complete report.
    return requested or None


def requested_formats(user_prompt: str) -> set[str]:
    q = (user_prompt or "").lower()
    has_pdf = "pdf" in q
    has_ppt = any(term in q for term in ("ppt", "pptx", "powerpoint", "slide deck", "presentation"))
    if has_pdf and not has_ppt:
        return {"pdf"}
    if has_ppt and not has_pdf:
        return {"pptx"}
    return {"pdf", "pptx"}


def generate_report_bundle(workbook_path: str | Path, out_dir: str | Path,
                           formats: set[str] | None = None,
                           user_prompt: str = "") -> dict[str, Path]:
    """Build only requested export formats from validated metrics-only data."""
    selected = select_report_categories(user_prompt)
    context = build_report_context(workbook_path, selected)
    if context["metric_count"] == 0:
        raise ValueError("The selected report scope contains no scored assessment parameters.")
    formats = formats or {"pdf", "pptx"}
    stamp=datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    root=Path(out_dir); root.mkdir(parents=True, exist_ok=True)
    outputs: dict[str, Path] = {}
    if "pptx" in formats:
        path=render_pptx(context,root/f"probe_sre_readiness_{stamp}.pptx")
        outputs["pptx"] = path
    if "pdf" in formats:
        path=render_pdf(context,root/f"probe_sre_readiness_{stamp}.pdf")
        outputs["pdf"] = path
    logger.info("metrics-only report generated: formats=%s metrics=%d categories=%s", sorted(outputs), context["metric_count"], list(context["categories"]))
    return outputs


def generate_report(workbook_path: str | Path, out_dir: str | Path) -> tuple[Path, bool]:
    """Backward-compatible entry point used by older callers."""
    outputs=generate_report_bundle(workbook_path,out_dir,formats={"pptx"})
    return outputs["pptx"], False
