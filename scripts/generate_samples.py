#!/usr/bin/env python3
"""可重复生成标书查重测试样本（samples/ 下 3 份混合格式投标书 + 1 份招标基准文件 + 埋入清单.md）。

运行方式：
    .venv/bin/python scripts/generate_samples.py
"""

from __future__ import annotations

import io
import math
import os
import random
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime
from typing import List, Optional, Tuple

import docx
import fitz
from docx.shared import Inches, Pt
from PIL import Image, ImageDraw, ImageFont

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SAMPLES_DIR = os.path.join(ROOT_DIR, "samples")

# 跨平台中文字体候选（macOS / Windows / Linux，仅用于生成测试样本图像与文字版 PDF）
_CJK_FONT_CANDIDATES = [
    # macOS
    "/System/Library/Fonts/STHeiti Medium.ttc",
    "/System/Library/Fonts/STHeiti Light.ttc",
    "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
    "/System/Library/Fonts/Supplemental/Songti.ttc",
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    # Windows
    os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", "msyh.ttc"),
    os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", "msyhbd.ttc"),
    os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", "simhei.ttf"),
    os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", "simsun.ttc"),
    # Linux
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
]


def _find_cjk_font() -> Optional[str]:
    for p in _CJK_FONT_CANDIDATES:
        if os.path.exists(p):
            return p
    return None


def _load_pil_font(size: int) -> ImageFont.ImageFont:
    font_path = _find_cjk_font()
    if font_path:
        try:
            return ImageFont.truetype(font_path, size=size)
        except Exception:
            pass
    return ImageFont.load_default()


# ---------------------------------------------------------------------------
# 1. 合成测试图片（证书、方案图原图/裁剪版、独有方案图、官方宣传图式干扰图、小图标）
# ---------------------------------------------------------------------------

def _make_certificate_image() -> Image.Image:
    """构造一张视觉细节丰富的 ISO9001 资质证书扫描件模拟图（960x680）。"""
    w, h = 960, 680
    img = Image.new("RGB", (w, h), (252, 249, 240))
    draw = ImageDraw.Draw(img)

    # 细腻底纹网格与防伪波浪线（提供真实扫描件纹理）
    for x in range(36, w - 36, 24):
        draw.line([(x, 36), (x, h - 36)], fill=(242, 237, 224), width=1)
    for y in range(36, h - 36, 24):
        draw.line([(36, y), (w - 36, y)], fill=(242, 237, 224), width=1)

    # 双层复古金色+深蓝花边外框
    draw.rectangle([20, 20, w - 20, h - 20], outline=(32, 66, 128), width=6)
    draw.rectangle([34, 34, w - 34, h - 34], outline=(186, 146, 62), width=3)
    draw.rectangle([42, 42, w - 42, h - 42], outline=(32, 66, 128), width=1)
    for cx, cy in [(42, 42), (w - 42, 42), (42, h - 42), (w - 42, h - 42)]:
        draw.ellipse([cx - 12, cy - 12, cx + 12, cy + 12], fill=(186, 146, 62), outline=(32, 66, 128), width=2)

    f_title = _load_pil_font(40)
    f_sub = _load_pil_font(22)
    f_body = _load_pil_font(20)
    f_small = _load_pil_font(16)

    draw.text((220, 72), "质量管理体系认证证书", fill=(22, 52, 110), font=f_title)
    draw.text((260, 128), "CERTIFICATE OF CONFORMITY (ISO 9001:2015)", fill=(120, 92, 36), font=f_sub)
    draw.line([(100, 166), (w - 100, 166)], fill=(186, 146, 62), width=2)

    draw.text((110, 198), "证书编号：ISO9001-2024-CN-88912", fill=(30, 30, 30), font=f_sub)
    draw.text((110, 242), "获证组织：华科建设工程集团有限公司", fill=(30, 30, 30), font=f_body)
    draw.text((110, 282), "统一社会信用代码：91110108MA0198245K", fill=(50, 50, 50), font=f_body)
    draw.text((110, 326), "认证范围：建筑智能化系统集成、数据中心机电安装及运维服务", fill=(40, 40, 40), font=f_body)
    draw.text((110, 368), "标准依据：GB/T 19001-2016 / ISO 9001:2015", fill=(40, 40, 40), font=f_body)
    draw.text((110, 412), "颁证日期：2024-06-15        有效期至：2027-06-14", fill=(40, 40, 40), font=f_body)

    # 左下角防伪二维码块（固定种子）
    rng = random.Random(20240615)
    qx, qy, cell = 115, 480, 6
    draw.rectangle([qx - 6, qy - 6, qx + 21 * cell + 6, qy + 21 * cell + 6], outline=(40, 40, 40), width=2)
    for r in range(21):
        for c in range(21):
            in_finder = (r < 6 and c < 6) or (r < 6 and c > 14) or (r > 14 and c < 6)
            if in_finder or rng.random() > 0.48:
                draw.rectangle(
                    [qx + c * cell, qy + r * cell, qx + (c + 1) * cell - 1, qy + (r + 1) * cell - 1],
                    fill=(25, 25, 25),
                )
    draw.text((265, 510), "国家认监委备案号：CNCA-R-2024-018", fill=(70, 70, 70), font=f_small)
    draw.text((265, 542), "发证机构：中质信联认证检测中心", fill=(70, 70, 70), font=f_small)
    draw.text((265, 574), "核验网址：cx.cnca.cn（离线仿真样本）", fill=(95, 95, 95), font=f_small)

    # 右下角红色公章
    scx, scy, sr = 760, 520, 72
    draw.ellipse([scx - sr, scy - sr, scx + sr, scy + sr], outline=(198, 34, 34), width=5)
    draw.ellipse([scx - sr + 8, scy - sr + 8, scx + sr - 8, scy + sr - 8], outline=(198, 34, 34), width=2)
    # 五角星
    star_pts = []
    for i in range(10):
        ang = math.radians(-90 + i * 36)
        rad = 24 if i % 2 == 0 else 10
        star_pts.append((scx + rad * math.cos(ang), scy + rad * math.sin(ang)))
    draw.polygon(star_pts, fill=(198, 34, 34))
    draw.text((scx - 42, scy + 30), "认证专用章", fill=(198, 34, 34), font=f_small)

    return img


def _make_architecture_diagram() -> Image.Image:
    """构造一张高细节《智慧园区网络与数据中心拓扑方案图》（1000x700），用于测试原图与裁剪版比对。"""
    w, h = 1000, 700
    img = Image.new("RGB", (w, h), (247, 250, 253))
    draw = ImageDraw.Draw(img)

    # 外框与标题条（裁剪版会裁掉外边缘部分）
    draw.rectangle([10, 10, w - 10, h - 10], outline=(48, 84, 150), width=4)
    draw.rectangle([14, 14, w - 14, 78], fill=(31, 78, 121))
    f_title = _load_pil_font(26)
    f_sec = _load_pil_font(18)
    f_lbl = _load_pil_font(15)
    draw.text((240, 30), "智慧政务中心核心网络与双活数据中心拓扑方案图", fill=(255, 255, 255), font=f_title)

    # 背景分区底框
    zones = [
        (55, 105, 945, 245, (232, 241, 252), (91, 155, 213), "核心接入与安全隔离区 (DMZ / 双防火墙集群)"),
        (55, 270, 945, 455, (236, 247, 238), (112, 173, 71), "核心交换与双活计算存储区 (Spine-Leaf + HCI)"),
        (55, 480, 945, 620, (254, 245, 232), (237, 125, 49), "终端感知与政务业务接入区 (IoT / 视频 / 审批终端)"),
    ]
    for x0, y0, x1, y1, bg, bd, label in zones:
        draw.rounded_rectangle([x0, y0, x1, y1], radius=12, fill=bg, outline=bd, width=2)
        draw.text((x0 + 16, y0 + 10), label, fill=bd, font=f_sec)

    # 顶层节点
    top_nodes = [
        (110, 150, 270, 222, "政务外网专线", (46, 117, 182)),
        (330, 150, 490, 222, "双机热备 FW-A", (192, 80, 77)),
        (540, 150, 700, 222, "双机热备 FW-B", (192, 80, 77)),
        (750, 150, 900, 222, "入侵防御 IPS", (128, 100, 162)),
    ]
    for x0, y0, x1, y1, txt, color in top_nodes:
        draw.rounded_rectangle([x0, y0, x1, y1], radius=8, fill=(255, 255, 255), outline=color, width=3)
        draw.rectangle([x0, y0, x1, y0 + 18], fill=color)
        draw.text((x0 + 16, y0 + 32), txt, fill=(30, 30, 30), font=f_lbl)

    # 中层双活机柜与交换机（含机柜条纹细节）
    mid_nodes = [
        (95, 315, 265, 430, "核心交换 S12700-A", (31, 78, 121)),
        (315, 315, 485, 430, "超融合集群 Node1-4", (56, 118, 29)),
        (535, 315, 705, 430, "全闪存双活存储", (56, 118, 29)),
        (755, 315, 915, 430, "核心交换 S12700-B", (31, 78, 121)),
    ]
    for idx, (x0, y0, x1, y1, txt, color) in enumerate(mid_nodes):
        draw.rounded_rectangle([x0, y0, x1, y1], radius=8, fill=(255, 255, 255), outline=color, width=3)
        # 机柜内部槽位线和状态指示灯
        for row_i in range(4):
            ry = y0 + 44 + row_i * 15
            draw.rectangle([x0 + 14, ry, x1 - 14, ry + 9], fill=(226, 232, 240), outline=(140, 150, 165), width=1)
            dot_c = (46, 180, 80) if (row_i + idx) % 2 == 0 else (240, 160, 30)
            draw.ellipse([x0 + 20, ry + 2, x0 + 26, ry + 8], fill=dot_c)
        draw.text((x0 + 12, y0 + 14), txt, fill=color, font=f_lbl)

    # 底层业务节点
    bot_nodes = [
        (100, 525, 275, 598, "大厅审批终端 x120"),
        (320, 525, 495, 598, "安防高清视频矩阵"),
        (540, 525, 715, 598, "能耗与动环传感网关"),
        (760, 525, 910, 598, "移动巡检安全接入"),
    ]
    for x0, y0, x1, y1, txt in bot_nodes:
        draw.rounded_rectangle([x0, y0, x1, y1], radius=6, fill=(255, 255, 255), outline=(210, 110, 35), width=2)
        draw.text((x0 + 14, y0 + 24), txt, fill=(50, 40, 30), font=f_lbl)

    # 交叉连线与标签
    links = [
        ((190, 222), (410, 222)),
        ((410, 222), (180, 315)),
        ((620, 222), (835, 315)),
        ((410, 222), (835, 315)),
        ((620, 222), (180, 315)),
        ((265, 372), (315, 372)),
        ((485, 372), (535, 372)),
        ((705, 372), (755, 372)),
        ((180, 430), (185, 525)),
        ((400, 430), (405, 525)),
        ((620, 430), (625, 525)),
        ((835, 430), (835, 525)),
    ]
    for p1, p2 in links:
        draw.line([p1, p2], fill=(64, 92, 130), width=3)

    # 底部图例栏（会被裁剪版裁掉）
    draw.text((60, 642), "图例：── 40G 万兆主干链路   ■ 双活冗余节点   ● 运行指示灯   版本：V3.2", fill=(90, 95, 105), font=f_lbl)
    return img


def _make_unique_schedule_diagram() -> Image.Image:
    """标书 C 独有的项目实施进度甘特图（920x580），与方案图完全无关。"""
    w, h = 920, 580
    img = Image.new("RGB", (w, h), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    f_title = _load_pil_font(24)
    f_lbl = _load_pil_font(16)

    draw.rectangle([0, 0, w, 68], fill=(38, 92, 74))
    draw.text((260, 20), "智联科技项目实施里程碑进度横道图", fill=(255, 255, 255), font=f_title)

    # 网格
    for m in range(1, 9):
        x = 220 + (m - 1) * 82
        draw.line([(x, 90), (x, 520)], fill=(220, 228, 224), width=1)
        draw.text((x + 18, 92), f"第{m}月", fill=(60, 80, 72), font=f_lbl)

    tasks = [
        ("1. 需求调研与勘察", 0, 1.5, (52, 152, 219)),
        ("2. 深化设计与评审", 1.0, 2.5, (46, 204, 113)),
        ("3. 设备采购与到货", 1.8, 4.0, (241, 196, 15)),
        ("4. 机房改造与布线", 2.8, 5.2, (230, 126, 34)),
        ("5. 系统集成与联调", 4.5, 6.6, (155, 89, 182)),
        ("6. 试运行与培训", 6.2, 7.5, (26, 188, 156)),
        ("7. 竣工验收与移交", 7.2, 8.0, (231, 76, 60)),
    ]
    for i, (name, s, e, color) in enumerate(tasks):
        y = 140 + i * 52
        draw.line([(40, y + 36), (w - 40, y + 36)], fill=(238, 240, 240), width=1)
        draw.text((40, y + 6), name, fill=(40, 40, 40), font=f_lbl)
        x0 = int(220 + s * 82)
        x1 = int(220 + e * 82)
        draw.rounded_rectangle([x0, y + 4, x1, y + 30], radius=6, fill=color)

    return img


def _make_promo_distractor_image(variant: int) -> Image.Image:
    """构造「官方宣传图式」干扰图：3 张图配色风格相近，但主体产品形态、构造与参数完全不同。

    variant=0: 机架式边缘计算网关（横向 2U 机箱 + 多网口面板）
    variant=1: 室外立杆智能球机摄像头（圆形镜头云台 + 支架 + 红外灯环）
    variant=2: 立式智能配电柜（竖向双开门机柜 + 液晶屏 + 断路器阵列）
    """
    w, h = 800, 560
    # 刻意使用相近的浅蓝白企业宣传画册底色，检验防误报能力
    img = Image.new("RGB", (w, h), (238, 245, 253))
    draw = ImageDraw.Draw(img)
    f_h = _load_pil_font(24)
    f_b = _load_pil_font(17)
    f_s = _load_pil_font(14)

    # 相似的企业蓝头部装饰条（模拟同行业厂家宣传册统一风格）
    draw.rectangle([0, 0, w, 62], fill=(20, 88, 168))
    draw.rectangle([0, h - 36, w, h], fill=(20, 88, 168))

    if variant == 0:
        draw.text((32, 16), "旗舰产品画册｜EG-9000 机架式边缘计算网关", fill=(255, 255, 255), font=f_h)
        # 左侧绘制横向 2U 机箱
        draw.rounded_rectangle([55, 190, 465, 345], radius=10, fill=(42, 48, 56), outline=(15, 20, 26), width=4)
        draw.rectangle([75, 215, 195, 315], fill=(22, 30, 38), outline=(90, 160, 230), width=2)
        # 8 个以太网口 + 光口
        for k in range(8):
            px = 215 + k * 28
            draw.rectangle([px, 225, px + 20, 255], fill=(205, 172, 65), outline=(25, 25, 25), width=1)
            draw.rectangle([px, 275, px + 20, 305], fill=(70, 145, 220), outline=(25, 25, 25), width=1)
        # 右侧参数卡
        draw.rounded_rectangle([500, 110, 760, 470], radius=12, fill=(255, 255, 255), outline=(170, 198, 230), width=2)
        specs = [
            "型号：EG-9000-Pro",
            "算力：64 TOPS INT8",
            "接口：16x 千兆电口 + 4x 10G光口",
            "安装：标准 19 寸 2U 机架",
            "电源：双冗余 550W 交流",
            "防护：IP30 机房级散热",
        ]
        for idx, sp in enumerate(specs):
            draw.text((520, 140 + idx * 50), sp, fill=(35, 50, 70), font=f_b)
        draw.text((32, h - 28), "华科优选设备｜官方产品手册示意（非共用素材）", fill=(220, 235, 255), font=f_s)

    elif variant == 1:
        draw.text((32, 16), "智能感知终端｜VC-4K 全景高速球型摄像机", fill=(255, 255, 255), font=f_h)
        # 右侧绘制大型球机云台（左右布局也不同）
        draw.rectangle([500, 115, 680, 145], fill=(175, 185, 198), outline=(70, 80, 90), width=2)
        draw.rectangle([570, 145, 610, 225], fill=(155, 166, 180), outline=(70, 80, 90), width=2)
        draw.ellipse([485, 215, 695, 425], fill=(245, 248, 252), outline=(65, 78, 95), width=4)
        draw.pieslice([485, 215, 695, 425], start=0, end=180, fill=(32, 38, 48), outline=(20, 24, 30), width=3)
        draw.ellipse([548, 290, 632, 374], fill=(18, 95, 175), outline=(200, 220, 240), width=4)
        draw.ellipse([572, 314, 608, 350], fill=(10, 20, 35), outline=(120, 200, 255), width=2)
        # 左侧圆角参数卡
        draw.rounded_rectangle([48, 120, 425, 465], radius=16, fill=(255, 255, 255), outline=(165, 195, 228), width=2)
        specs = [
            "型号：VC-4K-PTZ36",
            "传感器：1/1.8 英寸星光 CMOS",
            "光学变倍：36 倍自动对焦",
            "夜视距离：200 米激光补光",
            "云台范围：360°连续水平旋转",
            "防护等级：IP67 室外防雷防尘",
        ]
        for idx, sp in enumerate(specs):
            draw.text((70, 148 + idx * 48), sp, fill=(35, 50, 70), font=f_b)
        draw.text((32, h - 28), "启航工程选型｜安防感知产品图册示意", fill=(220, 235, 255), font=f_s)

    else:
        draw.text((32, 16), "配电系列产品｜PD-800 智能精密列头配电柜", fill=(255, 255, 255), font=f_h)
        # 居中立式双门配电柜 + 底部三列指标块
        draw.rectangle([295, 95, 505, 395], fill=(214, 222, 232), outline=(55, 68, 84), width=4)
        draw.line([(400, 95), (400, 395)], fill=(70, 82, 98), width=3)
        # 左侧触摸屏
        draw.rectangle([315, 125, 382, 185], fill=(22, 118, 195), outline=(30, 40, 50), width=2)
        # 右侧仪表盘
        draw.ellipse([425, 125, 480, 180], fill=(255, 255, 255), outline=(50, 60, 70), width=2)
        draw.line([(452, 152), (470, 138)], fill=(210, 40, 40), width=3)
        # 多排空开断路器
        for row_i in range(4):
            for col_i in range(5):
                bx = 314 + col_i * 35
                by = 225 + row_i * 34
                draw.rectangle([bx, by, bx + 24, by + 22], fill=(60, 65, 72), outline=(25, 28, 32), width=1)
                draw.rectangle([bx + 6, by + 6, bx + 18, by + 13], fill=(220, 65, 45))
        # 底部三张水平特性卡片
        cards = [
            (45, "双路主进线\nATS 自动切换"),
            (290, "72 路支路监测\n谐波实时告警"),
            (535, "模块化母排\n在线热插拔维护"),
        ]
        for cx, txt in cards:
            draw.rounded_rectangle([cx, 418, cx + 220, 500], radius=8, fill=(255, 255, 255), outline=(145, 180, 220), width=2)
            draw.text((cx + 22, 434), txt, fill=(30, 55, 85), font=f_b)
        draw.text((32, h - 28), "智联科技选型｜机房动力配电官方图册示意", fill=(220, 235, 255), font=f_s)

    return img


def _make_small_logo_icon() -> Image.Image:
    """构造 48x48 小装饰图标/Logo（应被尺寸阈值自动忽略，不计入重复图片）。"""
    img = Image.new("RGB", (48, 48), (24, 92, 175))
    draw = ImageDraw.Draw(img)
    draw.ellipse([8, 8, 40, 40], fill=(255, 255, 255))
    draw.rectangle([18, 18, 30, 30], fill=(24, 92, 175))
    return img


def _make_tender_site_layout_image() -> Image.Image:
    """构造招标文件附带《政务中心三层机房及弱电间平面红线图》（940x640），供三份投标文件共同引用。

    视觉风格采用暖灰建筑蓝图/施工红线平面图，与证书、网络拓扑、甘特图、蓝白宣传图完全不同。
    """
    w, h = 940, 640
    img = Image.new("RGB", (w, h), (250, 248, 242))
    draw = ImageDraw.Draw(img)
    f_title = _load_pil_font(24)
    f_room = _load_pil_font(17)
    f_dim = _load_pil_font(14)

    # 建筑图纸细方格底纹
    for gx in range(30, w - 30, 32):
        draw.line([(gx, 30), (gx, h - 30)], fill=(236, 232, 222), width=1)
    for gy in range(30, h - 30, 32):
        draw.line([(30, gy), (w - 30, gy)], fill=(236, 232, 222), width=1)

    # 图框与右下角工程签字图签
    draw.rectangle([22, 22, w - 22, h - 22], outline=(55, 52, 48), width=4)
    draw.rectangle([30, 30, w - 30, h - 30], outline=(95, 90, 82), width=1)
    draw.text((48, 42), "招标附图 1：某市政务服务中心综合楼三层弱电与机房改造红线图（1:100）", fill=(45, 40, 35), font=f_title)
    draw.line([(48, 78), (w - 48, 78)], fill=(120, 112, 100), width=2)

    # 建筑主体墙体（深炭灰粗线）
    draw.rectangle([75, 115, 760, 525], fill=(255, 254, 250), outline=(42, 44, 48), width=6)

    # 内部房间隔断
    # 左上：核心主机房
    draw.rectangle([75, 115, 390, 330], fill=(242, 246, 240), outline=(50, 55, 60), width=4)
    draw.text((155, 140), "A区：核心数据机房", fill=(35, 72, 45), font=f_room)
    draw.text((150, 168), "面积 148 ㎡｜承重 8kN/㎡", fill=(70, 85, 72), font=f_dim)
    # 机柜冷通道两排示意
    for row_y in (210, 268):
        for col_i in range(6):
            rx = 108 + col_i * 42
            draw.rectangle([rx, row_y, rx + 32, row_y + 34], fill=(92, 118, 102), outline=(35, 45, 40), width=2)

    # 右上：UPS 精密配电室
    draw.rectangle([390, 115, 610, 330], fill=(252, 242, 232), outline=(50, 55, 60), width=4)
    draw.text((425, 140), "B区：UPS 配电间", fill=(145, 72, 25), font=f_room)
    draw.text((425, 168), "双路市电 + N+1 冗余", fill=(115, 78, 52), font=f_dim)
    for bi in range(4):
        bx = 420 + bi * 42
        draw.rectangle([bx, 220, bx + 30, 295], fill=(216, 152, 92), outline=(95, 55, 22), width=2)

    # 右侧：强弱电竖井
    draw.rectangle([610, 115, 760, 330], fill=(238, 240, 248), outline=(50, 55, 60), width=4)
    draw.text((636, 165), "弱电主竖井", fill=(48, 62, 118), font=f_room)
    draw.line([(625, 210), (745, 315)], fill=(75, 88, 145), width=2)
    draw.line([(745, 210), (625, 315)], fill=(75, 88, 145), width=2)

    # 中部走廊
    draw.rectangle([75, 330, 760, 392], fill=(246, 244, 238), outline=(85, 85, 85), width=2)
    draw.text((310, 350), "公共设备搬运通道（净宽 2.4m）", fill=(85, 80, 72), font=f_room)

    # 下部：运维监控中心 + 备品备件室
    draw.rectangle([75, 392, 495, 525], fill=(245, 249, 252), outline=(50, 55, 60), width=4)
    draw.text((190, 412), "C区：综合运维监控大厅", fill=(32, 74, 112), font=f_room)
    # 弧形监控大屏与操作台
    draw.rectangle([120, 448, 450, 466], fill=(38, 86, 132))
    draw.rounded_rectangle([165, 482, 405, 508], radius=6, fill=(195, 212, 228), outline=(55, 78, 102), width=2)

    draw.rectangle([495, 392, 760, 525], fill=(248, 245, 250), outline=(50, 55, 60), width=4)
    draw.text((545, 435), "D区：备件及测试室", fill=(92, 58, 115), font=f_room)
    draw.text((545, 468), "预留桥架入户孔洞 x4", fill=(102, 82, 118), font=f_dim)

    # 醒目红色施工红线虚框（包围改造范围）
    red = (205, 32, 32)
    rx0, ry0, rx1, ry1 = 62, 102, 773, 538
    for x in range(rx0, rx1, 22):
        draw.line([(x, ry0), (min(x + 12, rx1), ry0)], fill=red, width=4)
        draw.line([(x, ry1), (min(x + 12, rx1), ry1)], fill=red, width=4)
    for y in range(ry0, ry1, 22):
        draw.line([(rx0, y), (rx0, min(y + 12, ry1))], fill=red, width=4)
        draw.line([(rx1, y), (rx1, min(y + 12, ry1))], fill=red, width=4)

    # 右侧指北针与图例
    cx, cy = 845, 165
    draw.ellipse([cx - 38, cy - 38, cx + 38, cy + 38], outline=(55, 52, 48), width=2)
    draw.polygon([(cx, cy - 32), (cx - 12, cy + 8), (cx, cy), (cx + 12, cy + 8)], fill=(195, 36, 36))
    draw.text((cx - 7, cy - 58), "N", fill=(45, 40, 35), font=f_room)

    # 右下角图签框
    draw.rectangle([785, 365, 902, 538], fill=(255, 255, 255), outline=(60, 60, 60), width=2)
    draw.text((796, 380), "招标基准图", fill=(195, 32, 32), font=f_room)
    draw.line([(785, 412), (902, 412)], fill=(90, 90, 90), width=1)
    draw.text((796, 424), "图号: ZB-03", fill=(50, 50, 50), font=f_dim)
    draw.text((796, 452), "比例: 1:100", fill=(50, 50, 50), font=f_dim)
    draw.text((796, 480), "红线: 改造界", fill=(195, 32, 32), font=f_dim)
    draw.text((796, 508), "日期: 2026.12", fill=(50, 50, 50), font=f_dim)

    # 底部尺寸标尺
    draw.line([(75, 566), (760, 566)], fill=(65, 65, 65), width=2)
    draw.line([(75, 558), (75, 574)], fill=(65, 65, 65), width=2)
    draw.line([(760, 558), (760, 574)], fill=(65, 65, 65), width=2)
    draw.text((345, 576), "轴线总宽 42,600 mm（详见招标技术规格书）", fill=(55, 52, 48), font=f_dim)

    return img


def _img_to_bytes(im: Image.Image, fmt: str = "PNG", **save_kwargs) -> bytes:
    buf = io.BytesIO()
    im.save(buf, format=fmt, **save_kwargs)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# 2. 埋入正文文本定义
# ---------------------------------------------------------------------------

# 埋入项 1：三份共同完全重复段落（A.docx / B.pdf / C.docx 一字不差）
COMMON_EXACT_PARA = (
    "本项目严格执行双活容灾架构与全链路自动化监控部署规范，针对核心数据库集群、"
    "应用负载均衡节点以及政务专网边界网关实施毫秒级健康探针检测与自动故障切换机制。"
    "在割接上线阶段，项目组将提前七个工作日完成全量压力压测、断点续传演练与回滚预案评审，"
    "确保业务切换窗口期控制在三十分钟以内，核心审批系统全年可用性达到百分之九十九点九九以上，"
    "所有运行日志与审计记录同步留存不少于一百八十天以备合规溯源核查。"
)

# 埋入项 2：A 与 B 之间改字/删句/调序的近似重复段落
NEAR_DUP_PARA_A = (
    "为保障项目按期高质量交付，我司设立由一级建造师担任总负责人的现场质量管理小组，"
    "实行材料进场三级验收制度与隐蔽工程影像留痕归档机制。每项关键工序完工后须经监理工程师、"
    "建设单位代表与施工班组长三方联合签字确认方可进入下道工序。同时每周五下午定期召开工程例会，"
    "梳理材料供应链风险与关键路径偏差，针对滞后节点立即启动夜间增援班组与备用设备调拨方案，"
    "全面确保总工期节点不延误、一次验收合格率达到百分之百。"
)

# B 相对 A：改了若干词语（我司->本公司、总负责人->项目总监、质量管理小组->质控小组等），删去中间“三方联合签字”整句，并微调后半句语序
NEAR_DUP_PARA_B = (
    "为保障项目按期高标准交付，本公司设立由一级建造师担任项目总监的现场质控小组，"
    "实行设备材料进场三级验收制度与隐蔽工程影像留痕归档机制。"
    "针对滞后节点立即启动夜间增援班组与备用设备调拨方案，同时每周五下午定期召开工程例会，"
    "梳理材料供应链风险与关键路径偏差，全面确保总工期节点按时完成、一次验收合格率达到百分之百。"
)

# ---------------------------------------------------------------------------
# 新增：招标基准文件原文与混合段落（用于验证片段级排除与单图排除）
# ---------------------------------------------------------------------------

# T1：招标文件原文段落（被 A/B/C 三份投标文件共同引用；导入招标基准后须全部排除，不计入重复率）
TENDER_QUOTED_PARA = (
    "本项目建设地点位于某市政务服务中心综合楼三至五层，总改造面积约三千二百平方米，"
    "涵盖综合布线系统、智能化弱电间改造、政务大厅排队叫号与信息发布系统及配套机房精密配电工程。"
    "所有投标人须严格响应国家现行建筑智能化工程施工质量验收规范，确保在合同签订后一百八十个日历日内"
    "完成全部设备供货、安装调试、第三方检测验收及竣工资料移交。"
)

# T3 前半段：招标文件原文（仅前半段出现在招标文件中）
TENDER_MIXED_PREFIX = (
    "根据招标文件评标办法与履约验收条款规定，中标人须在设备到货前提供原厂授权书、"
    "出厂合格证及第三方权威机构出具的型式检验报告，所有隐蔽工程须经监理单位旁站验收合格后方可封堵施工。"
)

# T3 后半段：非招标内容，由 B(PDF) 与 C(Word) 两份投标文件共同抄袭（招标文件里没有）
MIXED_PLAGIARIZED_SUFFIX = (
    "在此基础上，我方特别承诺引入全流程区块链存证监理平台与激光三维扫描复核工艺，"
    "对每处桥架弯头承重系数、机柜防静电接地阻值及光缆弯曲半径生成不可篡改的数字指纹台账，"
    "并向业主开放移动端实时抽检授权与违规自动停工熔断机制。"
)

# T3 混合段落：前半段招标原文 + 后半段两方共同抄袭
MIXED_PARAGRAPH = TENDER_MIXED_PREFIX + MIXED_PLAGIARIZED_SUFFIX

# 招标文件独有的其他常规条款（投标文件未引用）
TENDER_ONLY_PARAS = [
    (
        "本次公开招标采用综合评分法进行评审，其中商务部分占三十分、技术部分占五十分、报价部分占二十分。"
        "投标人须在开标截止时间前递交密封完好的纸质正本一份、副本四份及不可编辑电子光盘一张，逾期送达恕不接收。"
    ),
    (
        "开标现场将依法核验法定代表人授权委托书及投标保证金到账凭证。投标文件若出现实质性负偏离、"
        "关键资质证书超出有效期或不同投标人技术标异常雷同等情形，评标委员会有权依法按无效投标处理并上报监管部门。"
    ),
]

# 各份独有正文（互不重复）
UNIQUE_PARAS_A = [
    (
        "华科建设工程集团有限公司成立于二零零九年，总部位于北京海淀区，拥有电子与智能化工程专业承包一级资质"
        "与建筑机电安装工程专业承包一级资质。近五年来，我司独立承建了涵盖省级政务云机房、三甲医院智慧后勤"
        "及大型轨道交通弱电总包在内的四十二个重点信息化工程，累计获得鲁班奖参建荣誉两项、省部级优质工程奖九项。"
    ),
    (
        "在售后服务与驻场运维方面，华科建设将在本项目所在地派驻三名具备五年以上数据中心值守经验的专职工程师，"
        "提供全年三百六十五天、每日二十四小时的现场响应支持。一般硬件故障二小时内完成备件替换，核心网络板卡"
        "在本地备品库常备两套热备件，并每季度免费开展一次蓄电池放电测试、精密空调滤网清洗与安全漏洞扫描巡检。"
    ),
    (
        "针对旧机房向新机房平滑迁移的难点，我司制定了分批次灰度切流路线：第一阶段完成底层虚拟化平台搭建与存储"
        "双活同步；第二阶段选取非核心档案查询子系统进行四十八小时并行比对验证；第三阶段利用周末凌晨低峰时段"
        "完成核心审批与电子证照库最终切换，全过程配备独立旁路抓包仪实时比对交易报文一致性。"
    ),
]

UNIQUE_PARAS_B = [
    (
        "启航工程技术有限公司深耕华东及华北地区智慧城市基础设施建设十余年，专注于绿色低碳数据中心设计、"
        "微模块冷热通道封闭改造与分布式动环监控研发。公司建有占地两千平方米的预制化装配测试车间，可在设备"
        "发运前完成机柜线缆预端接、微模块通电老化与智能监控联动测试，大幅缩短现场安装调试周期。"
    ),
    (
        "本方案采用模块化液冷与变频行级空调混合制冷策略，通过对机柜进出风口温湿度梯度进行动态感知调节，"
        "将机房年均电能利用效率 PUE 稳定控制在一点二五以内。配套部署的智能母线槽具备插接箱温度在线光纤测温"
        "功能，一旦监测到接点温升超过设定阈值即自动推送声光告警至运维值班大屏与移动端运维助手。"
    ),
    (
        "在人员培训与知识转移阶段，启航工程将面向采购人信息中心管理员开设三期分层实操课程，覆盖日常巡检排障、"
        "配电应急倒闸演练、网络安全策略编排与国产化数据库备份恢复四大主题。每期培训均提供定制化纸质操作手册"
        "与录播视频教程，并在考核通过后颁发原厂联合认证的运维上岗证书。"
    ),
]

UNIQUE_PARAS_C = [
    (
        "智联科技股份有限公司是一家以国产信创集成与人工智能物联网平台为核心主业的国家级专精特新小巨人企业。"
        "公司研发团队占比超过百分之五十五，自主研发的智联数字孪生运维底座已完成与麒麟操作系统、达梦数据库及"
        "鲲鹏服务器的全栈兼容性互认证，广泛服务于能源电力、金融园区与智慧校园等关键行业客户。"
    ),
    (
        "在项目质量管控与进度协同上，智联科技依托自研的工程数字化看板系统，实现施工图纸版本追溯、物资二维码"
        "全生命周期扫码入库以及每日施工日志自动汇总。采购人可通过只读账号实时查看各楼层桥架敷设比例、光纤熔接"
        "衰减测试报表与整改闭环率，从源头杜绝偷工减料与进度虚报现象。"
    ),
    (
        "考虑到本项目涉及多部门涉密与敏感业务数据汇聚，我司严格遵循等保三级与商用密码应用安全性评估要求，"
        "在传输层全面采用国密 SM2/SM4 加密隧道，在存储层部署透明表空间加密与三权分立审计堡垒机，并承诺"
        "所有项目文档与拓扑资料均在脱敏环境下离线编制，严格遵守保密协议约定的全周期数据保护义务。"
    ),
    (
        "关于质保期满后的持续合作承诺，智联科技承诺质保期三年内所有原厂软件版本升级与安全补丁全部免费提供，"
        "质保期结束后若采购人继续委托维保，年度维保服务费不超过中标合同总价的百分之六，且关键易损零部件按"
        "不高于中标清单原报价的九折供应，切实降低业主长期全生命周期运维成本。"
    ),
]


# ---------------------------------------------------------------------------
# 3. 写入 .docx（支持注入自定义 Template/Company 元数据）与文字版 .pdf
# ---------------------------------------------------------------------------

def _patch_docx_app_xml(docx_path: str, template_name: str, company_name: str, application: str) -> None:
    """更新 .docx 压缩包内 docProps/app.xml 的 Template / Company / Application 字段。"""
    tmp_path = docx_path + ".tmp"
    with zipfile.ZipFile(docx_path, "r") as zin, zipfile.ZipFile(tmp_path, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename == "docProps/app.xml":
                ns = "http://schemas.openxmlformats.org/officeDocument/2006/extended-properties"
                ET.register_namespace("", ns)
                root = ET.fromstring(data)

                def _set_or_add(tag: str, value: str) -> None:
                    el = root.find(f"{{{ns}}}{tag}")
                    if el is None:
                        el = ET.SubElement(root, f"{{{ns}}}{tag}")
                    el.text = value

                _set_or_add("Template", template_name)
                _set_or_add("Company", company_name)
                _set_or_add("Application", application)
                data = ET.tostring(root, encoding="utf-8", xml_declaration=True)
            zout.writestr(item, data)
    os.replace(tmp_path, docx_path)


def _create_docx_bid(
    out_path: str,
    title: str,
    header_text: str,
    sections: List[Tuple[str, List[str], List[Tuple[str, bytes, float]]]],
    author: str,
    last_modified_by: str,
    created: datetime,
    modified: datetime,
    template_name: str,
    company_name: str,
    small_logo_bytes: bytes,
) -> None:
    doc = docx.Document()

    # 设置页眉页脚（验证页眉页脚自动忽略）
    sec = doc.sections[0]
    sec.header.paragraphs[0].text = header_text
    sec.footer.paragraphs[0].text = "第 1 页 / 共 4 页"

    # 封面标题与小图标 Logo（48x48，应被图片尺寸阈值自动忽略）
    h0 = doc.add_heading(title, level=0)
    h0.runs[0].font.size = Pt(18)
    p_logo = doc.add_paragraph()
    p_logo.add_run().add_picture(io.BytesIO(small_logo_bytes), width=Inches(0.5))

    # 目录章节（验证目录自动忽略）
    doc.add_heading("目录", level=1)
    doc.add_paragraph("第一章 企业概况与项目理解 .......................... 1")
    doc.add_paragraph("第二章 施工组织与技术方案 .......................... 2")
    doc.add_paragraph("第三章 质量保证与售后服务 .......................... 3")
    doc.add_paragraph("第四章 资质证书与设备选型 .......................... 4")

    for sec_title, paras, imgs in sections:
        doc.add_heading(sec_title, level=1)
        for text in paras:
            doc.add_paragraph(text)
        for caption, img_bytes, width_in in imgs:
            if caption:
                doc.add_paragraph(caption)
            p_img = doc.add_paragraph()
            p_img.add_run().add_picture(io.BytesIO(img_bytes), width=Inches(width_in))

    core = doc.core_properties
    core.author = author
    core.last_modified_by = last_modified_by
    core.created = created
    core.modified = modified
    core.title = title
    core.subject = "智慧政务中心升级改造项目投标文件"
    core.revision = 3

    doc.save(out_path)
    _patch_docx_app_xml(out_path, template_name, company_name, "Microsoft Office Word")


def _create_pdf_bid(
    out_path: str,
    title: str,
    header_text: str,
    pages_spec: List[Tuple[str, List[str], List[Tuple[str, bytes, float, float]]]],
    author: str,
    created_pdf_str: str,
    modified_pdf_str: str,
    small_logo_bytes: bytes,
) -> None:
    """使用 PyMuPDF 生成真实文字版 PDF（含可复制 UTF-8 中文文字层、页眉页脚与嵌入图像）。"""
    pdf = fitz.open()
    font_path = _find_cjk_font()

    for page_idx, (sec_heading, paras, imgs) in enumerate(pages_spec, start=1):
        page = pdf.new_page(width=595, height=842)  # A4
        if font_path:
            page.insert_font(fontname="cjk", fontfile=font_path)
            fname = "cjk"
        else:
            fname = "china-ss"

        # 重复页眉与页脚页码（验证 PDF 页眉页脚自动过滤）
        page.insert_textbox(
            fitz.Rect(45, 22, 550, 44),
            header_text,
            fontsize=9,
            fontname=fname,
            color=(0.45, 0.45, 0.45),
        )
        page.insert_textbox(
            fitz.Rect(45, 804, 550, 826),
            f"第 {page_idx} 页 / 共 {len(pages_spec)} 页",
            fontsize=9,
            fontname=fname,
            align=fitz.TEXT_ALIGN_CENTER,
            color=(0.45, 0.45, 0.45),
        )

        y = 66.0
        if page_idx == 1:
            page.insert_textbox(
                fitz.Rect(50, y, 545, y + 34),
                title,
                fontsize=16,
                fontname=fname,
                color=(0.1, 0.2, 0.4),
            )
            y += 38
            # 插入 48x48 小 Logo（验证 PDF 小图标过滤）
            page.insert_image(fitz.Rect(50, y, 86, y + 36), stream=small_logo_bytes)
            y += 46

        if sec_heading:
            page.insert_textbox(
                fitz.Rect(50, y, 545, y + 28),
                sec_heading,
                fontsize=14,
                fontname=fname,
                color=(0.08, 0.25, 0.48),
            )
            y += 32

        for para in paras:
            # 粗略估算所需高度（中文每行约 38 字，行高 ~17pt）
            est_lines = max(2, math.ceil(len(para) / 36.0) + 1)
            box_h = max(36.0, est_lines * 18.0 + 10.0)
            rect = fitz.Rect(50, y, 545, min(785.0, y + box_h))
            page.insert_textbox(rect, para, fontsize=11, fontname=fname, lineheight=1.35)
            y += box_h + 6.0

        for caption, img_bytes, target_w, target_h in imgs:
            if caption:
                page.insert_textbox(fitz.Rect(50, y, 545, y + 22), caption, fontsize=10, fontname=fname)
                y += 24
            rect = fitz.Rect(50, y, 50 + target_w, min(780.0, y + target_h))
            page.insert_image(rect, stream=img_bytes)
            y += target_h + 14

    pdf.set_metadata(
        {
            "title": title,
            "subject": "智慧政务中心升级改造项目投标文件",
            "author": author,
            "creator": "Microsoft Word 2021 (Exported to PDF)",
            "producer": "PyMuPDF Prototype Generator",
            "creationDate": created_pdf_str,
            "modDate": modified_pdf_str,
        }
    )
    try:
        pdf.subset_fonts()
    except Exception:
        pass
    pdf.save(out_path, garbage=4, deflate=True)
    pdf.close()


def _write_manifest(out_path: str, include_tender: bool = True) -> None:
    tender_section = ""
    if include_tender:
        tender_section = """
## 独立招标基准文件（不计入投标方、不进入两两矩阵）

| 文件名 | 格式 | 角色 | 元数据 |
| --- | --- | --- | --- |
| `tender_招标文件.docx` | Word (`.docx`) | 招标基准文件（排除基准） | 作者=`招标代理中心`，创建=`2026-12-01 09:00:00`，模板=`TenderStandard_2026.dotm` |

## 新增招标基准排除验证埋入项（与 P1–P7 完全区分）

| 编号 | 埋入类别 | 招标基准位置 | 投标文件出现位置 | 预期查重结果 |
| --- | --- | --- | --- | --- |
| **T1** | **三方共同引用的招标原文段落** | `tender_招标文件.docx` 第三章 采购需求与技术指标（约 153 字建设地点、面积与 180 天工期条款） | A：第一章<br>B：第1页（第一章）<br>C：第一章 | **带 `--tender`**：三份均整段排除，不出现在重复命中/矩阵/重复率中，仅进入默认折叠的「已排除」审计清单；<br>**不带 `--tender`**：正常检出为三方共同完全重复段落 |
| **T2** | **三方共同引用的招标图片（含缩放版）** | `tender_招标文件.docx` 第三章 采购需求与技术指标（`940x640` PNG《三层弱电与机房改造红线图》） | A：第五章（`940x640` PNG 原图）<br>B：第5页（`940x640` PNG 嵌入 PDF）<br>C：第五章（`658x448` 70% 缩放 JPG, quality=70） | **带 `--tender`**：三份（含 C 的缩放压缩版）均按单图排除，不进入图片重复组与图片矩阵，仅进入「已排除」清单；<br>**不带 `--tender`**：正常检出为三方共同重复图片组 |
| **T3** | **混合段落（前半段招标原文 + 后半段两方共同抄袭）** | `tender_招标文件.docx` 第四章 评分标准与履约验收条款（仅含前半段 86 字验收条款，**不含后半段**） | B：第3页（第三章，PDF）<br>C：第三章（Word）<br>前半段完全引用招标条款 + 后半段 102 字「区块链存证监理平台与激光三维扫描」共同抄袭 | **带 `--tender`**：按**片段级**剥离前半段招标原文并记入「已排除」清单，**后半段抄袭内容仍在 B↔C 之间准确检出**（100% 完全重复，跨 PDF↔Word 定位准确）；<br>**不带 `--tender`**：整段在 B↔C 之间检出 |
"""

    content = f"""# 测试标书样本埋入清单

> 本清单由 `scripts/generate_samples.py` 自动同步生成，用于核对标书查重引擎的检出率、误报控制与招标基准片段级排除效果。

## 参检测试投标文件（混合格式，共 3 份）

| 文件名 | 格式 | 模拟投标单位 | 文档元数据（故意埋入的痕迹线索） |
| --- | --- | --- | --- |
| `bid_A_华科建设.docx` | Word (`.docx`) | 华科建设工程集团有限公司 | 作者=`张伟`，最后修改人=`张伟`，创建=`2026-12-20 14:10:00`，模板=`BidTemplate_2026_V2.dotm` |
| `bid_B_启航工程.pdf` | 文字版 PDF (`.pdf`) | 启航工程技术有限公司 | 作者=`张伟`（**与 A 作者相同**），创建=`2026-12-20 14:28:00`（**与 A 仅差 18 分钟**） |
| `bid_C_智联科技.docx` | Word (`.docx`) | 智联科技股份有限公司 | 作者=`李明`，最后修改人=`王芳`，创建=`2026-12-22 09:35:00`，模板=`Normal.dotm` |
{tender_section}
## 原有核心埋入项明细与预期查重结果（P1–P7 保持不变）

| 编号 | 埋入类别 | 所在文件与定位 | 具体构造方法 | 预期检出结果 |
| --- | --- | --- | --- | --- |
| **P1** | **三方共同完全重复段落**（含跨格式 Word↔PDF） | A：第二章 施工组织与技术方案<br>B：第2页（第二章 技术实施方案）<br>C：第二章 工程实施方案 | 同一段 188 字双活容灾与割接保障长段落，三份一字不差 | **必须检出**：进入「三方共同重复文字清单」，相似度 100%，准确标注 Word 章节与 PDF 页码 |
| **P2** | **两份之间改字/删句/调序近似重复段落** | A：第三章 质量保证与工期控制<br>B：第3页（第三章 质量与工期保障） | B 在 A 的 174 字质量管控段落基础上替换 10 余处同义词、删去“三方联合签字”整句并调换后半句顺序；C 为独有内容 | **必须检出**：A↔B 命中「近似重复」（且仅在 A↔B 命中），定位准确 |
| **P3** | **三方共同证书图片（含缩放+压缩转格式）** | A：第四章 资质证书与设备选型（`960x680` PNG）<br>B：第4页（`960x680` PNG 嵌入 PDF）<br>C：第四章 资质证书与产品展示（`624x442` JPG, quality=55） | 同一张 ISO9001 证书（编号 `ISO9001-2024-CN-88912`），C 缩放至 65% 并转为有损低质量 JPEG | **必须检出**：三份聚为同一个「三方共同重复图片组」（高风险）；本地无 OCR 时明确标注「OCR 未启用」 |
| **P4** | **两份之间裁剪过的同一张方案图** | A：第二章 施工组织与技术方案（`1000x700` PNG 原图）<br>B：第2页（`700x490` JPG 非对称裁边版） | 对《核心网络与双活数据中心拓扑方案图》裁掉上 14%、下 16%、左 12%、右 18% 并转为 JPEG 质量 82 后插入 B；C 放独有甘特图 | **必须检出**：A↔B 命中「裁剪/局部复用」（高风险），局部特征 RANSAC + 重叠区 NCC 校验通过；C 独有甘特图不误报 |
| **P5** | **官方宣传图式干扰图（测防误报）** | A：第四章（`800x560` 边缘网关宣传图）<br>B：第4页（`800x560` 高速球机宣传图）<br>C：第四章（`800x560` 智能配电柜宣传图） | 三张图刻意共用相似的蓝白企业画册配色与蓝底页眉条风格，但主体设备结构、外形与参数完全不同 | **不得误报**：三张干扰图之间以及与其他图片均不得被判为重复 |
| **P6** | **忽略规则验证项（目录、页眉页脚、小图标）** | A、B、C 三份均含相同页眉、页码、目录行及 `48x48` 装饰小 Logo | 目录带点线页码、重复页眉页脚、`48x48` 小 Logo（低于 `80x80` 阈值） | **自动忽略**：不计入正文重复率，小 Logo 不产生图片误报，过滤统计写入报告 |
| **P7** | **文档痕迹雷同线索** | A 与 B | 作者同为 `张伟`，创建时间相差 18 分钟 | **必须检出**：在文档痕迹模块标出作者一致（高风险）与创建时间接近（提示核验） |
"""
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write(content)


def _generate_impl(output_dir: str, include_tender_items: bool) -> Tuple[str, str, str, Optional[str]]:
    os.makedirs(output_dir, exist_ok=True)

    # 1. 生成图片素材
    cert_orig = _make_certificate_image()
    cert_png_bytes = _img_to_bytes(cert_orig, "PNG")
    # 缩放 65% + JPEG quality 55 压缩转格式版本（给标书 C）
    cert_scaled = cert_orig.resize((int(cert_orig.width * 0.65), int(cert_orig.height * 0.65)), Image.LANCZOS)
    cert_jpg_compressed_bytes = _img_to_bytes(cert_scaled, "JPEG", quality=55)

    arch_orig = _make_architecture_diagram()
    arch_png_bytes = _img_to_bytes(arch_orig, "PNG")
    # 非对称裁边（上 14%、下 16%、左 12%、右 18%）+ JPEG quality 82（给标书 B）
    aw, ah = arch_orig.size
    crop_box = (int(aw * 0.12), int(ah * 0.14), int(aw * 0.82), int(ah * 0.84))
    arch_cropped = arch_orig.crop(crop_box)
    arch_cropped_jpg_bytes = _img_to_bytes(arch_cropped, "JPEG", quality=82)

    unique_gantt_bytes = _img_to_bytes(_make_unique_schedule_diagram(), "PNG")

    # 官方宣传图式干扰图（风格相近、内容完全不同的 3 张图）
    promo_a_bytes = _img_to_bytes(_make_promo_distractor_image(0), "PNG")
    promo_b_bytes = _img_to_bytes(_make_promo_distractor_image(1), "JPEG", quality=88)
    promo_c_bytes = _img_to_bytes(_make_promo_distractor_image(2), "PNG")

    small_logo_bytes = _img_to_bytes(_make_small_logo_icon(), "PNG")

    # 招标附图素材（原图 PNG + 70% 缩放 JPEG 压缩版）
    tender_site_orig = _make_tender_site_layout_image()
    tender_site_png_bytes = _img_to_bytes(tender_site_orig, "PNG")
    tender_site_scaled = tender_site_orig.resize(
        (int(tender_site_orig.width * 0.70), int(tender_site_orig.height * 0.70)),
        Image.LANCZOS,
    )
    tender_site_scaled_jpg_bytes = _img_to_bytes(tender_site_scaled, "JPEG", quality=70)

    common_header = "某市智慧政务中心升级改造项目 — 投标文件（技术标）"

    # 2. 生成标书 A (.docx)
    path_a = os.path.join(output_dir, "bid_A_华科建设.docx")
    a_sec1_paras = [UNIQUE_PARAS_A[0], UNIQUE_PARAS_A[2]]
    if include_tender_items:
        a_sec1_paras.append(TENDER_QUOTED_PARA)
    a_sections = [
        ("第一章 企业概况与项目理解", a_sec1_paras, []),
        (
            "第二章 施工组织与技术方案",
            [COMMON_EXACT_PARA],
            [("图 2-1 核心网络与双活数据中心拓扑方案图（原图）", arch_png_bytes, 5.4)],
        ),
        ("第三章 质量保证与工期控制", [NEAR_DUP_PARA_A, UNIQUE_PARAS_A[1]], []),
        (
            "第四章 资质证书与设备选型",
            [],
            [
                ("图 4-1 质量管理体系认证证书扫描件", cert_png_bytes, 4.8),
                ("图 4-2 拟投入边缘计算网关产品宣传图", promo_a_bytes, 4.6),
            ],
        ),
    ]
    if include_tender_items:
        a_sections.append(
            (
                "第五章 项目现场平面红线图",
                [],
                [("图 5-1 三层弱电与机房改造红线图（引用招标图）", tender_site_png_bytes, 5.2)],
            )
        )
    _create_docx_bid(
        out_path=path_a,
        title="某市智慧政务中心升级改造项目投标文件（华科建设）",
        header_text=common_header,
        sections=a_sections,
        author="张伟",
        last_modified_by="张伟",
        created=datetime(2026, 12, 20, 14, 10, 0),
        modified=datetime(2026, 12, 20, 16, 45, 0),
        template_name="BidTemplate_2026_V2.dotm",
        company_name="华科建设工程集团有限公司",
        small_logo_bytes=small_logo_bytes,
    )

    # 3. 生成标书 B (文字版 .pdf)
    path_b = os.path.join(output_dir, "bid_B_启航工程.pdf")
    b_page1_paras = [
        "第一章 企业概况与节能技术路线 ...................... 1",
        "第二章 技术实施方案与网络拓扑 ...................... 2",
        "第一章 企业概况与节能技术路线",
        UNIQUE_PARAS_B[0],
        UNIQUE_PARAS_B[1],
    ]
    if include_tender_items:
        b_page1_paras.append(TENDER_QUOTED_PARA)

    b_page3_paras = [NEAR_DUP_PARA_B, UNIQUE_PARAS_B[2]]
    if include_tender_items:
        b_page3_paras.append(MIXED_PARAGRAPH)

    b_pages = [
        ("目录", b_page1_paras, []),
        (
            "第二章 技术实施方案与网络拓扑",
            [COMMON_EXACT_PARA],
            [("图 2-1 网络与双活中心架构示意图（裁边复用版）", arch_cropped_jpg_bytes, 420, 294)],
        ),
        ("第三章 质量与工期保障及培训计划", b_page3_paras, []),
        (
            "第四章 资质证明与前端设备展示",
            [],
            [
                ("图 4-1 ISO9001 质量体系认证证书", cert_png_bytes, 360, 255),
                ("图 4-2 拟投入高速球型摄像机官方宣传图", promo_b_bytes, 350, 245),
            ],
        ),
    ]
    if include_tender_items:
        b_pages.append(
            (
                "第五章 项目现场平面红线图",
                [],
                [("图 5-1 三层弱电与机房改造红线图（引用招标图）", tender_site_png_bytes, 420, 286)],
            )
        )
    _create_pdf_bid(
        out_path=path_b,
        title="某市智慧政务中心升级改造项目投标文件（启航工程）",
        header_text=common_header,
        pages_spec=b_pages,
        author="张伟",
        created_pdf_str="D:20261220142800+08'00'",
        modified_pdf_str="D:20261220170200+08'00'",
        small_logo_bytes=small_logo_bytes,
    )

    # 4. 生成标书 C (.docx)
    path_c = os.path.join(output_dir, "bid_C_智联科技.docx")
    c_sec1_paras = [UNIQUE_PARAS_C[0], UNIQUE_PARAS_C[2]]
    if include_tender_items:
        c_sec1_paras.append(TENDER_QUOTED_PARA)
    c_sec3_paras = [UNIQUE_PARAS_C[3]]
    if include_tender_items:
        c_sec3_paras.append(MIXED_PARAGRAPH)
    c_sections = [
        ("第一章 公司实力与信创能力", c_sec1_paras, []),
        (
            "第二章 工程实施方案与进度安排",
            [COMMON_EXACT_PARA, UNIQUE_PARAS_C[1]],
            [("图 2-1 项目实施里程碑进度横道图", unique_gantt_bytes, 5.2)],
        ),
        ("第三章 长期运维与质保承诺", c_sec3_paras, []),
        (
            "第四章 资质证书与产品展示",
            [],
            [
                ("图 4-1 质量管理体系认证证书（压缩缩放版）", cert_jpg_compressed_bytes, 4.5),
                ("图 4-2 拟投入智能列头配电柜官方宣传图", promo_c_bytes, 4.6),
            ],
        ),
    ]
    if include_tender_items:
        c_sections.append(
            (
                "第五章 项目现场平面红线图",
                [],
                [("图 5-1 三层弱电与机房改造红线图（缩放引用版）", tender_site_scaled_jpg_bytes, 4.8)],
            )
        )
    _create_docx_bid(
        out_path=path_c,
        title="某市智慧政务中心升级改造项目投标文件（智联科技）",
        header_text=common_header,
        sections=c_sections,
        author="李明",
        last_modified_by="王芳",
        created=datetime(2026, 12, 22, 9, 35, 0),
        modified=datetime(2026, 12, 22, 18, 20, 0),
        template_name="Normal.dotm",
        company_name="智联科技股份有限公司",
        small_logo_bytes=small_logo_bytes,
    )

    # 5. 生成独立招标基准文件 (.docx)
    path_tender: Optional[str] = None
    if include_tender_items:
        path_tender = os.path.join(output_dir, "tender_招标文件.docx")
        _create_docx_bid(
            out_path=path_tender,
            title="某市智慧政务中心升级改造项目 — 公开招标文件",
            header_text="某市智慧政务中心升级改造项目 — 公开招标文件（招标编号：ZFCG-2026-089）",
            sections=[
                ("第一章 招标公告与投标人须知", [TENDER_ONLY_PARAS[0]], []),
                ("第二章 开标与评标纪律要求", [TENDER_ONLY_PARAS[1]], []),
                (
                    "第三章 采购需求与技术指标",
                    [TENDER_QUOTED_PARA],
                    [("附图 1：三层弱电与机房改造红线图", tender_site_png_bytes, 5.2)],
                ),
                ("第四章 评分标准与履约验收条款", [TENDER_MIXED_PREFIX], []),
            ],
            author="招标代理中心",
            last_modified_by="采购人审核组",
            created=datetime(2026, 12, 1, 9, 0, 0),
            modified=datetime(2026, 12, 2, 15, 30, 0),
            template_name="TenderStandard_2026.dotm",
            company_name="某市政府采购中心",
            small_logo_bytes=small_logo_bytes,
        )

    manifest_path = os.path.join(output_dir, "埋入清单.md")
    _write_manifest(manifest_path, include_tender=include_tender_items)

    return path_a, path_b, path_c, path_tender


def generate_round1_baseline(output_dir: str) -> Tuple[str, str, str]:
    """生成第一轮基线样本（不含招标基准埋入项，专供第一轮 7 项回归测试复用）。"""
    path_a, path_b, path_c, _ = _generate_impl(output_dir, include_tender_items=False)
    return path_a, path_b, path_c


def generate_all(output_dir: str = SAMPLES_DIR) -> Tuple[str, str, str, str]:
    """生成完整测试样本（3 份混合格式投标书 + 1 份招标基准文件 + 埋入清单.md）。"""
    path_a, path_b, path_c, path_tender = _generate_impl(output_dir, include_tender_items=True)
    assert path_tender is not None
    manifest_path = os.path.join(output_dir, "埋入清单.md")

    print(f"[samples] 已生成 3 份测试标书、1 份招标基准文件及埋入清单至: {output_dir}")
    for p in (path_a, path_b, path_c, path_tender, manifest_path):
        print(f"  - {os.path.basename(p)} ({os.path.getsize(p):,} bytes)")
    return path_a, path_b, path_c, path_tender


if __name__ == "__main__":
    generate_all()
