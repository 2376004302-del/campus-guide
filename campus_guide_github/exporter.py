# -*- coding: utf-8 -*-
"""行程单导出：生成带示意图、时间表与二维码的 PDF。"""
import io
import math
import os
from xml.sax.saxutils import escape

from PIL import Image, ImageDraw, ImageFont
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    Image as PDFImage,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

FONT_CANDIDATES = [
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/simhei.ttf",
    "C:/Windows/Fonts/simsun.ttc",
    "C:/Windows/Fonts/Deng.ttf",
]

PIL_FONT_CANDIDATES = [
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/simhei.ttf",
    "C:/Windows/Fonts/simsun.ttc",
]

_FONT_NAME = None
_PIL_FONTS = {}

# 地图底图：与网页端一致，使用高清参考示意图（1280×1723，裁剪顶部 130px）
MAP_IMG_W = 1280
MAP_IMG_H_FULL = 1723
MAP_CROP_TOP = 130
MAP_IMG_H = MAP_IMG_H_FULL - MAP_CROP_TOP

# 与 static/js/app.js 中 POI_DISPLAY_OVERRIDES 保持一致（百分比坐标）
POI_DISPLAY_OVERRIDES = {
    "P01": (36.8, 12.2),
    "P04": (43.4, 28.3),
    "P12": (27.0, 53.2),
    "P13": (36.6, 43.8),
    "P16": (8.2, 23.8),
    "P17": (8.3, 19.5),
    "P19": (6.0, 56.9),
    "P25": (59.0, 23.0),
    "P29": (80.0, 17.4),
    "P31": (56.2, 30.9),
    "P32": (54.0, 32.9),
    "P33": (46.5, 48.4),
    "P34": (55.6, 50.3),
    "P35": (49.5, 59.8),
    "P36": (48.3, 61.8),
    "P37": (18.9, 61.5),
    "P38": (34.3, 63.8),
    "P39": (24.7, 76.8),
    "P40": (34.5, 82.8),
    "P44": (40.3, 92.2),
    "P45": (8.6, 55.4),
    "P46": (11.3, 60.8),
    "P47": (54.0, 56.5),
}


def _ensure_pdf_font():
    global _FONT_NAME
    if _FONT_NAME:
        return _FONT_NAME
    for path in FONT_CANDIDATES:
        if not os.path.exists(path):
            continue
        try:
            name = "CampusCJK"
            pdfmetrics.registerFont(TTFont(name, path, subfontIndex=0))
            _FONT_NAME = name
            return name
        except Exception:
            continue
    raise RuntimeError("未找到可用的中文字体")


def _pil_font(size, bold=False):
    key = (size, bold)
    if key in _PIL_FONTS:
        return _PIL_FONTS[key]
    candidates = list(PIL_FONT_CANDIDATES)
    if bold:
        candidates = ["C:/Windows/Fonts/msyhbd.ttc", "C:/Windows/Fonts/simhei.ttf"] + candidates
    for path in candidates:
        if os.path.exists(path):
            try:
                font = ImageFont.truetype(path, size, index=0)
                _PIL_FONTS[key] = font
                return font
            except Exception:
                continue
    font = ImageFont.load_default()
    _PIL_FONTS[key] = font
    return font


def qr_png(data, box_size=6):
    """生成二维码 PNG 字节。"""
    import qrcode

    qr = qrcode.QRCode(border=2, box_size=box_size)
    qr.add_data(data)
    qr.make(fit=True)
    image = qr.make_image(fill_color="#1f4d3a", back_color="white")
    output = io.BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


def _text_metrics(draw, text, font):
    try:
        bbox = draw.textbbox((0, 0), text, font=font)
        return bbox[2] - bbox[0], bbox[3] - bbox[1]
    except AttributeError:  # Pillow < 8
        return draw.textsize(text, font=font)


def _draw_centered(draw, cx, cy, text, font, fill):
    try:
        draw.text((cx, cy), text, font=font, fill=fill, anchor="mm")
    except Exception:
        w, h = _text_metrics(draw, text, font)
        draw.text((cx - w / 2.0, cy - h / 2.0 - 1), text, fill=fill, font=font)


def _catmull_rom(points, samples=14):
    if len(points) < 3:
        return list(points)
    out = []
    n = len(points)
    for i in range(n - 1):
        p0 = points[max(i - 1, 0)]
        p1 = points[i]
        p2 = points[i + 1]
        p3 = points[min(i + 2, n - 1)]
        for j in range(samples):
            t = j / float(samples)
            t2 = t * t
            t3 = t2 * t
            out.append((
                0.5 * ((2 * p1[0]) + (-p0[0] + p2[0]) * t
                       + (2 * p0[0] - 5 * p1[0] + 4 * p2[0] - p3[0]) * t2
                       + (-p0[0] + 3 * p1[0] - 3 * p2[0] + p3[0]) * t3),
                0.5 * ((2 * p1[1]) + (-p0[1] + p2[1]) * t
                       + (2 * p0[1] - 5 * p1[1] + 4 * p2[1] - p3[1]) * t2
                       + (-p0[1] + 3 * p1[1] - 3 * p2[1] + p3[1]) * t3),
            ))
    out.append(points[-1])
    return out


def _draw_dashed(draw, start, end, fill, width=4, dash=12, gap=10):
    dx = end[0] - start[0]
    dy = end[1] - start[1]
    length = (dx * dx + dy * dy) ** 0.5
    if length <= 0:
        return
    ux, uy = dx / length, dy / length
    pos = 0.0
    while pos < length:
        nxt = min(pos + dash, length)
        draw.line(
            (start[0] + ux * pos, start[1] + uy * pos, start[0] + ux * nxt, start[1] + uy * nxt),
            fill=fill, width=width,
        )
        pos += dash + gap


def _draw_dashed_polyline(draw, points, fill, width=4, dash=12, gap=10):
    for i in range(len(points) - 1):
        _draw_dashed(draw, points[i], points[i + 1], fill, width, dash, gap)


def _draw_polyline_arrows(draw, points, fill, spacing=95, size=9):
    if len(points) < 2:
        return
    seg = []
    total = 0.0
    for i in range(1, len(points)):
        dx = points[i][0] - points[i - 1][0]
        dy = points[i][1] - points[i - 1][1]
        length = (dx * dx + dy * dy) ** 0.5
        seg.append(length)
        total += length
    if total < spacing * 0.8:
        return
    target = spacing * 0.6
    acc = 0.0
    for i in range(1, len(points)):
        length = seg[i - 1]
        if length <= 0:
            continue
        while target < acc + length and target < total - 12:
            t = (target - acc) / length
            x = points[i - 1][0] + (points[i][0] - points[i - 1][0]) * t
            y = points[i - 1][1] + (points[i][1] - points[i - 1][1]) * t
            angle = math.atan2(points[i][1] - points[i - 1][1], points[i][0] - points[i - 1][0])
            draw.polygon([
                (x + math.cos(angle) * size, y + math.sin(angle) * size),
                (x + math.cos(angle + 2.4) * size, y + math.sin(angle + 2.4) * size),
                (x + math.cos(angle - 2.4) * size, y + math.sin(angle - 2.4) * size),
            ], fill=fill)
            target += spacing
        acc += length


def build_map_png(itinerary, pois, width=None, height=None):
    """以参考示意图为底图绘制校园路线图（与网页端底图一致）。"""
    base_path = os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "static", "img", "campus_map.jpg"
    )
    if os.path.exists(base_path):
        image = Image.open(base_path).convert("RGB")
        if image.size != (MAP_IMG_W, MAP_IMG_H):
            image = image.resize((MAP_IMG_W, MAP_IMG_H), Image.LANCZOS)
    else:
        image = Image.new("RGB", (MAP_IMG_W, MAP_IMG_H), "#f5f8f2")
    W, H = image.size
    draw = ImageDraw.Draw(image)

    def point(poi_id, x, y):
        override = POI_DISPLAY_OVERRIDES.get(poi_id)
        if override:
            x, y = override
        return (
            x / 100.0 * MAP_IMG_W,
            y / 100.0 * MAP_IMG_H_FULL - MAP_CROP_TOP,
        )

    stops = itinerary.get("stops") or []
    points = [
        point(stop.get("poi_id"), stop.get("x", 50), stop.get("y", 50))
        for stop in stops
    ]

    if len(points) >= 2:
        route_path = itinerary.get("route_path") or []
        if len(route_path) >= 2:
            curve = [point(None, item[0], item[1]) for item in route_path]
        else:
            curve = _catmull_rom(points)
        if itinerary.get("return_minutes", 0) > 0:
            return_path = itinerary.get("return_path") or []
            if len(return_path) >= 2:
                _draw_dashed_polyline(
                    draw, [point(None, item[0], item[1]) for item in return_path],
                    "#6c9a7d", width=4, dash=12, gap=10,
                )
            else:
                _draw_dashed(draw, points[-1], points[0], "#6c9a7d", width=4, dash=12, gap=10)
        draw.line(curve, fill=(255, 255, 255), width=17, joint="curve")
        draw.line(curve, fill="#2f7d4f", width=10, joint="curve")
        _draw_polyline_arrows(draw, curve, (255, 255, 255))

    num_font = _pil_font(26, bold=True)
    label_font = _pil_font(24, bold=True)
    for index, stop in enumerate(stops):
        if index >= len(points):
            break
        x, y = points[index]
        radius = 25 if index == 0 else 23
        fill = "#1f5d3c" if index == 0 else "#2f7d4f"
        draw.ellipse(
            (x - radius - 4, y - radius - 4, x + radius + 4, y + radius + 4),
            fill="#ffffff",
        )
        draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=fill)
        _draw_centered(draw, x, y - 1, str(index + 1), num_font, "white")

        name = stop.get("name", "")
        if not name:
            continue
        tw, th = _text_metrics(draw, name, label_font)
        pad_x, pad_y = 10, 7
        box_w, box_h = tw + pad_x * 2, th + pad_y * 2
        lx = x + radius + 10
        if lx + box_w > W - 8:
            lx = x - radius - 10 - box_w
        lx = max(8, lx)
        ly = y - box_h / 2.0
        if ly < 8:
            ly = y + radius + 6
        if ly + box_h > H - 8:
            ly = H - 8 - box_h
        try:
            draw.rounded_rectangle(
                (lx, ly, lx + box_w, ly + box_h), radius=10,
                fill="#fffdf7", outline="#2f7d4f", width=2,
            )
        except AttributeError:  # Pillow < 8
            draw.rectangle((lx, ly, lx + box_w, ly + box_h), fill="#fffdf7", outline="#2f7d4f")
        _draw_centered(draw, lx + box_w / 2.0, ly + box_h / 2.0 - 1, name, label_font, "#23352a")

    output = io.BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


def build_pdf(itinerary, pois, share_url=""):
    """生成 PDF 字节流。"""
    font = _ensure_pdf_font()
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        rightMargin=20 * mm,
        leftMargin=20 * mm,
        topMargin=16 * mm,
        bottomMargin=16 * mm,
        title="校园导览行程单",
        author="智慧校园导览与研学路线规划系统",
    )

    title_style = ParagraphStyle(
        "TitleCJK",
        fontName=font,
        fontSize=20,
        leading=26,
        alignment=TA_CENTER,
        textColor=colors.HexColor("#1f4d3a"),
        spaceAfter=4,
        wordWrap="CJK",
    )
    sub_style = ParagraphStyle(
        "SubCJK",
        fontName=font,
        fontSize=9,
        leading=14,
        textColor=colors.HexColor("#5b6b60"),
        alignment=TA_CENTER,
        wordWrap="CJK",
    )
    body_style = ParagraphStyle(
        "BodyCJK",
        fontName=font,
        fontSize=9.5,
        leading=15,
        textColor=colors.HexColor("#2b332d"),
        wordWrap="CJK",
    )
    small_style = ParagraphStyle(
        "SmallCJK",
        fontName=font,
        fontSize=8,
        leading=12,
        textColor=colors.HexColor("#3e4a41"),
        wordWrap="CJK",
    )
    cell_style = ParagraphStyle(
        "CellCJK",
        fontName=font,
        fontSize=8,
        leading=11.5,
        textColor=colors.HexColor("#2b332d"),
        wordWrap="CJK",
    )

    story = []
    story.append(Paragraph(escape(itinerary.get("title", "校园导览行程单")), title_style))
    meta = "%s ｜ %s ｜ 计划 %s 分钟 ｜ 生成于 %s" % (
        itinerary.get("audience", "访客"),
        _style_label(itinerary.get("style", "classic")),
        itinerary.get("duration_min", 0),
        itinerary.get("created_at", ""),
    )
    story.append(Paragraph(escape(meta), sub_style))
    story.append(Spacer(1, 4 * mm))

    summary = [
        ["点位", str(itinerary.get("stop_count", 0))],
        ["参观用时", "%d 分钟" % itinerary.get("total_visit_minutes", 0)],
        ["步行用时", "%d 分钟 / %d 米" % (
            itinerary.get("total_walk_minutes", 0),
            itinerary.get("total_meters", 0),
        )],
        ["预计结束", itinerary.get("end_time", "")],
    ]
    summary_table = Table(summary, colWidths=[30 * mm, 52 * mm])
    summary_table.setStyle(
        TableStyle(
            [
                ("FONTNAME", (0, 0), (-1, -1), font),
                ("FONTSIZE", (0, 0), (-1, -1), 8.5),
                ("TEXTCOLOR", (0, 0), (0, -1), colors.HexColor("#5b6b60")),
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f1f6ee")),
                ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#d7e2d2")),
                ("INNERGRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#e2eadf")),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    summary_block = summary_table
    if share_url:
        try:
            qr = qr_png(share_url)
            qr_image = PDFImage(io.BytesIO(qr), width=25 * mm, height=25 * mm)
            qr_cell = Table(
                [[qr_image], [Paragraph("扫码在手机上查看行程", small_style)]],
                colWidths=[76 * mm],
            )
            qr_cell.setStyle(
                TableStyle(
                    [
                        ("ALIGN", (0, 0), (-1, -1), "RIGHT"),
                        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                        ("LEFTPADDING", (0, 0), (-1, -1), 0),
                        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                        ("TOPPADDING", (0, 0), (-1, -1), 0),
                        ("BOTTOMPADDING", (0, 0), (-1, -1), 1),
                    ]
                )
            )
            summary_block = Table(
                [[summary_table, qr_cell]], colWidths=[86 * mm, 84 * mm]
            )
            summary_block.setStyle(
                TableStyle(
                    [
                        ("VALIGN", (0, 0), (-1, -1), "TOP"),
                        ("LEFTPADDING", (0, 0), (-1, -1), 0),
                        ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                    ]
                )
            )
        except Exception:
            pass
    story.append(summary_block)
    story.append(Spacer(1, 4 * mm))

    try:
        map_png = build_map_png(itinerary, pois)
        map_width = 104 * mm
        map_height = map_width * MAP_IMG_H / float(MAP_IMG_W)
        map_image = PDFImage(io.BytesIO(map_png), width=map_width, height=map_height)
        map_image.hAlign = "CENTER"
        story.append(map_image)
    except Exception:
        pass
    story.append(Spacer(1, 4 * mm))

    rows = [
        [
            Paragraph("序号", cell_style),
            Paragraph("点位", cell_style),
            Paragraph("到达", cell_style),
            Paragraph("停留", cell_style),
            Paragraph("讲解要点", cell_style),
        ]
    ]
    for stop in itinerary.get("stops") or []:
        detail_parts = [escape(stop.get("explanation") or "")]
        if stop.get("safety_tip"):
            detail_parts.append("<br/>安全提示：" + escape(stop["safety_tip"]))
        if stop.get("research_task"):
            detail_parts.append("<br/>研学任务：" + escape(stop["research_task"]))
        rows.append(
            [
                Paragraph(str(stop.get("order", "")), cell_style),
                Paragraph(escape(stop.get("name", "")), cell_style),
                Paragraph(stop.get("arrive", ""), cell_style),
                Paragraph("%s 分钟" % stop.get("visit_minutes", 0), cell_style),
                Paragraph("".join(detail_parts), cell_style),
            ]
        )
    table = Table(
        rows,
        colWidths=[11 * mm, 32 * mm, 16 * mm, 15 * mm, 96 * mm],
        repeatRows=1,
    )
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#2f7d4f")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), font),
                ("FONTSIZE", (0, 0), (-1, 0), 8.5),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#d7e2d2")),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f7faf5")]),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    story.append(table)
    story.append(Spacer(1, 4 * mm))

    notes = itinerary.get("notes") or []
    if notes:
        story.append(Paragraph("行程说明", body_style))
        for note in notes:
            story.append(Paragraph("· " + escape(note), small_style))
        story.append(Spacer(1, 2 * mm))

    def on_page(canvas, document):
        canvas.saveState()
        canvas.setFont(font, 8)
        canvas.setFillColor(colors.HexColor("#8a988f"))
        canvas.drawCentredString(
            A4[0] / 2.0, 9 * mm, "智慧校园导览与研学路线规划系统 · 第 %d 页" % document.page
        )
        canvas.restoreState()

    doc.build(story, onFirstPage=on_page, onLaterPages=on_page)
    return buffer.getvalue()


def _style_label(style):
    return {
        "classic": "经典路线",
        "family": "亲子路线",
        "relaxed": "省力路线",
        "research": "研学路线",
    }.get(style, "经典路线")
