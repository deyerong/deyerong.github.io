# -*- coding: utf-8 -*-
"""把水印烧进 PDF 每一页（真实像素，不可移除）。

做法：先用 reportlab 画一张与原页同尺寸的透明水印层，
再用 pypdf 的 merge_page 叠到每一页上。

为什么要烧进 PDF 而不是只在网页上盖一层：
  网页上盖的水印，截图/另存就能去掉；
  烧进 PDF 内容里的水印，是页面的一部分 —— 对方即使拿到源 PDF，
  也带着「谁在看」的溯源信息。
"""
import io
import os
import sys

from pypdf import PdfReader, PdfWriter
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas as rl_canvas


def _font_name():
    """reportlab 需要注册一个能显示中文的字体。"""
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    windir = os.environ.get("WINDIR", r"C:\Windows")
    cands = [
        (os.path.join(windir, "Fonts", "msyh.ttc"), "WQY"),
        (os.path.join(windir, "Fonts", "simhei.ttf"), "SIMHEI"),
        (os.path.join(windir, "Fonts", "simsun.ttc"), "SIMSUN"),
    ]
    for path, alias in cands:
        if not os.path.isfile(path):
            continue
        try:
            # .ttc 需要 subfontIndex
            if path.lower().endswith(".ttc"):
                pdfmetrics.registerFont(TTFont(alias, path, subfontIndex=0))
            else:
                pdfmetrics.registerFont(TTFont(alias, path))
            return alias
        except Exception:
            continue
    return "Helvetica"   # 兜底：只能显示英文


def _watermark_layer(width, height, lines, angle=32):
    """生成一页透明水印层（PDF 字节流）。"""
    buf = io.BytesIO()
    c = rl_canvas.Canvas(buf, pagesize=(width, height))
    fname = _font_name()

    diag = (width ** 2 + height ** 2) ** 0.5
    step_x = diag / 5.0
    step_y = height / 5.5

    c.saveState()
    c.translate(width / 2.0, height / 2.0)
    c.rotate(angle)
    c.translate(-diag / 2.0, -diag / 2.0)

    base = max(16.0, min(width, height) * 0.045)
    idx = 0
    y = -height
    while y < diag + height:
        x = -diag
        while x < diag + width:
            for i, ln in enumerate(lines):
                fs = base if i == 0 else base * 0.78
                c.setFont(fname, fs)
                c.setFillAlpha(0.16 if i == 0 else 0.11)
                c.setFillColorRGB(0, 0, 0)
                c.drawString(x + 1.2, y + 1.2 + i * base * 1.5, ln)
                c.setFillColorRGB(1, 1, 1)
                c.drawString(x, y + i * base * 1.5, ln)
            x += step_x
        y += step_y
    c.restoreState()

    # 底部一条实心标记条，便于快速辨认
    c.saveState()
    c.setFillAlpha(0.55)
    c.setFillColorRGB(0, 0, 0)
    tag = " · ".join([x for x in lines if x])
    fs = base * 0.9
    c.setFont(fname, fs)
    tw = c.stringWidth(tag, fname, fs)
    c.rect(0, 0, width, fs * 2.0, stroke=0, fill=1)
    c.setFillAlpha(0.92)
    c.setFillColorRGB(1, 1, 1)
    c.drawString(max(10, (width - tw) / 2.0), fs * 0.62, tag)
    c.restoreState()

    c.showPage()
    c.save()
    buf.seek(0)
    return buf


def watermark_pdf(src, dst, lines):
    """给 PDF 每一页烧上水印，输出到 dst。"""
    # pypdf 7 要求页面先挂到 writer 上才能 merge_page，
    # 所以用 clone_from 复制一份再逐页合并。
    writer = PdfWriter(clone_from=src)
    pages = writer.pages

    for page in pages:
        try:
            w = float(page.mediabox.width)
            h = float(page.mediabox.height)
        except Exception:
            w, h = 595.0, 842.0

        layer_buf = _watermark_layer(w, h, lines)
        layer_buf.seek(0)
        layer = PdfReader(layer_buf).pages[0]
        try:
            page.merge_page(layer, over=True)
        except TypeError:
            page.merge_page(layer)

    # 保留元数据
    try:
        reader = PdfReader(src)
        if reader.metadata:
            for k, v in reader.metadata.items():
                if v:
                    try:
                        writer.add_metadata({k: v})
                    except Exception:
                        pass
    except Exception:
        pass

    os.makedirs(os.path.dirname(dst), exist_ok=True)
    with open(dst, "wb") as f:
        writer.write(f)
    return len(pages)


def pdf_page_count(path):
    try:
        return len(PdfReader(path).pages)
    except Exception:
        return 0


if __name__ == "__main__":
    # 自测：造一个 PDF 并加水印
    import reportlab.lib.pagesizes as ps
    buf = io.BytesIO()
    c = rl_canvas.Canvas(buf, pagesize=ps.A4)
    c.setFont("Helvetica", 24)
    c.drawString(120, 700, "Self test PDF")
    c.showPage()
    c.setFont("Helvetica", 18)
    c.drawString(120, 700, "Page 2")
    c.save()
    buf.seek(0)
    tmp = os.path.join(os.environ.get("TEMP", "."), "_wm_test.pdf")
    with open(tmp, "wb") as f:
        f.write(buf.getvalue())
    n = watermark_pdf(tmp, tmp.replace(".pdf", "_wm.pdf"),
                      ["李庆妍 · 评审专用", "2026-12-16 · 编号 Q7K2"])
    print("watermark_pdf OK, 页数 =", n)
