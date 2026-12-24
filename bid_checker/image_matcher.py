"""图片查重核心模块。

三级比对管线（全离线，防官方宣传图/风格相近图误报）：
1. 精确哈希（SHA-256 原始字节 + 规范化 RGB 像素哈希）-> 捕获完全相同或无损转格式图片；
2. 感知哈希（64-bit DCT pHash + 64-bit 梯度 dHash）+ 64x64 灰度 NCC 校验
   -> 捕获缩放、JPEG 压缩、转格式、轻度水印；
3. 局部特征点（SIFT + Lowe's Ratio Test）+ 相似变换几何校验（RANSAC estimateAffinePartial2D）
   + 空间覆盖率校验 + 重叠区域像素 NCC 验证
   -> 捕获裁剪（含非对称裁边）、局部复用、较重水印、裁剪+缩放组合，同时把风格相似但内容不同的干扰图拦截在门外。
4. 可插拔证书 OCR 编号交叉比对：若启用了本地 OCR 且证书编号一致，标为高风险。
"""

from __future__ import annotations

import hashlib
import io
import math
from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import Dict, List, Optional, Set, Tuple

import cv2
import numpy as np
from PIL import Image

from bid_checker.config import CheckConfig
from bid_checker.models import DocumentData, ImageDuplicateGroup, ImageItem, ImageMatchPair
from bid_checker.ocr import OCRBackend, extract_certificate_info


@dataclass
class _ImageFeatureCache:
    canonical_pixel_sha256: str
    phash_int: int
    dhash_int: int
    gray64_vec: np.ndarray
    gray_work: np.ndarray  # max side <= 800
    keypoints: List[cv2.KeyPoint]
    descriptors: Optional[np.ndarray]


def _decode_rgb_image(raw_bytes: bytes) -> Optional[np.ndarray]:
    """将图片字节解码为白底 RGB uint8 numpy 数组（消除 PNG 透明底与 JPEG 白底差异）。"""
    try:
        with Image.open(io.BytesIO(raw_bytes)) as im:
            if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
                rgba = im.convert("RGBA")
                bg = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
                bg.paste(rgba, mask=rgba.split()[3])
                rgb = bg.convert("RGB")
            else:
                rgb = im.convert("RGB")
            return np.asarray(rgb, dtype=np.uint8)
    except Exception:
        return None


def _compute_phash(gray: np.ndarray) -> Tuple[int, str]:
    """64-bit DCT 感知哈希（pHash）。"""
    resized = cv2.resize(gray, (32, 32), interpolation=cv2.INTER_AREA).astype(np.float32)
    dct = cv2.dct(resized)
    low_freq = dct[:8, :8].flatten()
    # 用除 DC 分量外的 63 个系数中位数做阈值
    median_val = float(np.median(low_freq[1:]))
    bits = 0
    for val in low_freq:
        bits = (bits << 1) | (1 if val > median_val else 0)
    return bits, f"{bits:016x}"


def _compute_dhash(gray: np.ndarray) -> Tuple[int, str]:
    """64-bit 水平梯度差异哈希（dHash）。"""
    resized = cv2.resize(gray, (9, 8), interpolation=cv2.INTER_AREA)
    diff = resized[:, 1:] > resized[:, :-1]
    bits = 0
    for val in diff.flatten():
        bits = (bits << 1) | (1 if bool(val) else 0)
    return bits, f"{bits:016x}"


def _hamming_distance(a: int, b: int) -> int:
    return bin(a ^ b).count("1")


def _normalized_vector(arr: np.ndarray) -> np.ndarray:
    v = arr.astype(np.float32).flatten()
    mean = float(v.mean())
    v = v - mean
    norm = float(np.linalg.norm(v))
    if norm < 1e-6:
        return np.zeros_like(v)
    return v / norm


def _pearson_ncc(vec_a: np.ndarray, vec_b: np.ndarray) -> float:
    if vec_a.size == 0 or vec_a.size != vec_b.size:
        return 0.0
    return float(np.dot(vec_a, vec_b))


def _build_features(img: ImageItem, sift: cv2.SIFT) -> Optional[_ImageFeatureCache]:
    rgb = _decode_rgb_image(img.raw_bytes)
    if rgb is None:
        return None
    h, w = rgb.shape[:2]
    if img.width == 0 or img.height == 0:
        img.width, img.height = w, h

    # 规范化像素 SHA-256（无损转格式可直接命中）
    canon_sha = hashlib.sha256(rgb.tobytes()).hexdigest()
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)

    phash_int, phash_hex = _compute_phash(gray)
    dhash_int, dhash_hex = _compute_dhash(gray)
    img.phash = phash_hex
    img.dhash = dhash_hex

    gray64 = cv2.resize(gray, (64, 64), interpolation=cv2.INTER_AREA)
    gray64_vec = _normalized_vector(gray64)

    # 归一化工作分辨率（长边 <= 800）加速 SIFT 并增强跨尺度稳定性
    max_side = max(h, w)
    if max_side > 800:
        scale = 800.0 / max_side
        gray_work = cv2.resize(
            gray,
            (max(1, int(round(w * scale))), max(1, int(round(h * scale)))),
            interpolation=cv2.INTER_AREA,
        )
    else:
        gray_work = gray

    kps, des = sift.detectAndCompute(gray_work, None)
    return _ImageFeatureCache(
        canonical_pixel_sha256=canon_sha,
        phash_int=phash_int,
        dhash_int=dhash_int,
        gray64_vec=gray64_vec,
        gray_work=gray_work,
        keypoints=list(kps) if kps is not None else [],
        descriptors=des,
    )


def prepare_document_images(
    doc: DocumentData,
    config: CheckConfig,
    ocr_backend: OCRBackend,
    sift: cv2.SIFT,
) -> Tuple[Dict[str, _ImageFeatureCache], Dict[str, int]]:
    """对文档内图片应用忽略规则、提取视觉特征并执行可选离线 OCR。"""
    ignore = config.ignore
    stats: Dict[str, int] = defaultdict(int)
    feature_cache: Dict[str, _ImageFeatureCache] = {}

    # 统计同一文档内完全相同图片的重复次数（识别每页重复出现的页眉 Logo/模板图）
    sha_counts = Counter(img.sha256 for img in doc.images if img.sha256)

    for img in doc.images:
        # 1. 显式哈希黑名单（用户标记忽略的 Logo/模板图）
        if img.sha256 in ignore.ignore_image_sha256:
            img.ignored_reason = "已配置忽略图片(SHA256)"
            stats["配置忽略图"] += 1
            continue

        # 2. 尺寸/面积阈值（自动过滤小图标、装饰条、小 Logo）
        area = img.width * img.height
        if (
            img.width < ignore.min_image_width
            or img.height < ignore.min_image_height
            or area < ignore.min_image_area
        ):
            img.ignored_reason = f"小图标/Logo({img.width}x{img.height})"
            stats["小图标/Logo"] += 1
            continue

        # 3. 同一文档内高频重复出现的模板图/页眉 Logo
        if (
            ignore.ignore_repeated_in_doc_min_count > 0
            and sha_counts[img.sha256] >= ignore.ignore_repeated_in_doc_min_count
        ):
            img.ignored_reason = f"文档内高频模板图(出现{sha_counts[img.sha256]}次)"
            stats["高频模板图"] += 1
            continue

        feat = _build_features(img, sift)
        if feat is None:
            img.ignored_reason = "无法解码的图片"
            stats["无法解码图片"] += 1
            continue

        if img.phash in ignore.ignore_image_phashes:
            img.ignored_reason = "已配置忽略图片(pHash)"
            stats["配置忽略图"] += 1
            continue

        feature_cache[img.image_id] = feat

        # 可插拔离线 OCR（未启用时如实记录状态，不做假数据）
        ocr_res = ocr_backend.recognize(img.raw_bytes)
        img.ocr_status = ocr_res.status
        if ocr_res.enabled and ocr_res.text:
            img.ocr_text = ocr_res.text
            cert_info = extract_certificate_info(ocr_res.text)
            img.cert_numbers = cert_info.cert_numbers
            img.cert_company = cert_info.company_name
            img.cert_expiry = cert_info.expiry_date

    return feature_cache, dict(stats)


def _match_by_local_features(
    fa: _ImageFeatureCache,
    fb: _ImageFeatureCache,
    config: CheckConfig,
) -> Optional[Tuple[float, int, float, bool]]:
    """使用 SIFT + Lowe Ratio + RANSAC 相似变换 + 重叠区域 NCC 校验局部复用与裁剪。

    返回: (similarity, inlier_count, overlap_ncc, is_cropped) 或 None
    """
    if (
        fa.descriptors is None
        or fb.descriptors is None
        or len(fa.keypoints) < config.feature_min_inliers
        or len(fb.keypoints) < config.feature_min_inliers
    ):
        return None

    matcher = cv2.BFMatcher(cv2.NORM_L2)
    raw_matches = matcher.knnMatch(fa.descriptors, fb.descriptors, k=2)

    good = []
    for pair in raw_matches:
        if len(pair) < 2:
            continue
        m, n = pair
        if m.distance < config.feature_ratio_test * n.distance:
            good.append(m)

    # 去重：避免多个源点映射到同一目标点造成虚高内点数
    best_by_train: Dict[int, cv2.DMatch] = {}
    for m in good:
        prev = best_by_train.get(m.trainIdx)
        if prev is None or m.distance < prev.distance:
            best_by_train[m.trainIdx] = m
    good = list(best_by_train.values())

    if len(good) < config.feature_min_good_matches:
        return None

    pts_a = np.float32([fa.keypoints[m.queryIdx].pt for m in good]).reshape(-1, 1, 2)
    pts_b = np.float32([fb.keypoints[m.trainIdx].pt for m in good]).reshape(-1, 1, 2)

    # 相似变换（等比缩放 + 旋转 + 平移），防止自由单应矩阵在干扰图上过拟合
    matrix, inlier_mask = cv2.estimateAffinePartial2D(
        pts_a,
        pts_b,
        method=cv2.RANSAC,
        ransacReprojThreshold=4.0,
        maxIters=3000,
        confidence=0.995,
    )
    if matrix is None or inlier_mask is None:
        return None

    mask_flat = inlier_mask.ravel().astype(bool)
    inliers = int(mask_flat.sum())
    inlier_ratio = inliers / len(good)
    if inliers < config.feature_min_inliers or inlier_ratio < config.feature_min_inlier_ratio:
        return None

    # 校验尺度与旋转角度合理性
    scale = math.hypot(float(matrix[0, 0]), float(matrix[0, 1]))
    if scale < (1.0 / config.feature_max_scale_ratio) or scale > config.feature_max_scale_ratio:
        return None

    angle_deg = abs(math.degrees(math.atan2(float(matrix[1, 0]), float(matrix[0, 0]))))
    # 允许接近 0° / 90° / 180° / 270° 的旋转扫描
    rot_err = min(abs(angle_deg - k) for k in (0.0, 90.0, 180.0, 270.0))
    if rot_err > config.feature_max_rotation_deg:
        return None

    # 校验内点空间分布覆盖率（防止仅匹配了角落小徽标或文字行）
    inlier_a = pts_a[mask_flat].reshape(-1, 2)
    inlier_b = pts_b[mask_flat].reshape(-1, 2)
    ha, wa = fa.gray_work.shape[:2]
    hb, wb = fb.gray_work.shape[:2]

    cov_a = (
        (float(inlier_a[:, 0].max() - inlier_a[:, 0].min()) * float(inlier_a[:, 1].max() - inlier_a[:, 1].min()))
        / max(1.0, float(wa * ha))
    )
    cov_b = (
        (float(inlier_b[:, 0].max() - inlier_b[:, 0].min()) * float(inlier_b[:, 1].max() - inlier_b[:, 1].min()))
        / max(1.0, float(wb * hb))
    )
    if max(cov_a, cov_b) < config.feature_min_bbox_coverage or min(cov_a, cov_b) < config.feature_min_bbox_coverage * 0.45:
        return None

    # 关键防误报步骤：将图 A 按几何变换映射到图 B 画布，检验重叠区像素级 NCC
    warped_a = cv2.warpAffine(
        fa.gray_work,
        matrix,
        (wb, hb),
        flags=cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=0,
    )
    ones_mask = np.full((ha, wa), 255, dtype=np.uint8)
    warped_mask = cv2.warpAffine(
        ones_mask,
        matrix,
        (wb, hb),
        flags=cv2.INTER_NEAREST,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=0,
    )
    # 轻微腐蚀边缘 2px，消除插值边界伪影
    kernel = np.ones((5, 5), np.uint8)
    valid = cv2.erode(warped_mask, kernel, iterations=1) > 0
    overlap_pixels = int(valid.sum())
    if overlap_pixels < 1000:
        return None

    overlap_ratio_b = overlap_pixels / max(1.0, float(wb * hb))
    # 反推重叠区在 A 中的占比（按变换尺度折算）
    overlap_ratio_a = overlap_pixels / max(1.0, float(wa * ha) * (scale ** 2))
    if max(overlap_ratio_a, overlap_ratio_b) < 0.25:
        return None

    vec_wa = _normalized_vector(warped_a[valid])
    vec_b = _normalized_vector(fb.gray_work[valid])
    overlap_ncc = _pearson_ncc(vec_wa, vec_b)
    if overlap_ncc < config.feature_min_overlap_ncc:
        return None

    # 判断是否为裁剪/局部复用
    is_cropped = (min(overlap_ratio_a, overlap_ratio_b) < 0.90) or (
        abs((wa / max(1.0, float(ha))) - (wb / max(1.0, float(hb)))) > 0.08
    )
    inlier_conf = min(1.0, inliers / 60.0)
    sim = 0.70 * overlap_ncc + 0.30 * (0.5 * inlier_conf + 0.5 * min(1.0, inlier_ratio * 1.4))
    sim = max(0.0, min(0.99, sim))
    return round(sim, 4), inliers, round(overlap_ncc, 4), is_cropped


def compare_image_pair(
    img_a: ImageItem,
    img_b: ImageItem,
    fa: _ImageFeatureCache,
    fb: _ImageFeatureCache,
    config: CheckConfig,
) -> Optional[ImageMatchPair]:
    """执行单对图片的三级视觉比对 + 证书编号交叉核对。"""
    shared_certs = sorted(set(img_a.cert_numbers) & set(img_b.cert_numbers))

    # Tier 1: 原始字节或规范化 RGB 像素完全一致
    if img_a.sha256 == img_b.sha256 or fa.canonical_pixel_sha256 == fb.canonical_pixel_sha256:
        detail = "文件哈希完全一致" if img_a.sha256 == img_b.sha256 else "无损像素完全一致（转格式）"
        if shared_certs:
            detail += f"；证书编号一致: {', '.join(shared_certs)}"
        return ImageMatchPair(
            doc_a=img_a.doc_id,
            doc_b=img_b.doc_id,
            image_a=img_a,
            image_b=img_b,
            match_type="exact",
            similarity=1.0,
            phash_distance=0,
            dhash_distance=0,
            gray_ncc=1.0,
            matched_cert_numbers=shared_certs,
            detail=detail,
        )

    phash_dist = _hamming_distance(fa.phash_int, fb.phash_int)
    dhash_dist = _hamming_distance(fa.dhash_int, fb.dhash_int)
    gray_ncc = round(_pearson_ncc(fa.gray64_vec, fb.gray64_vec), 4)

    # Tier 2: 全局感知哈希 + 64x64 灰度 NCC 验证（缩放、JPEG 压缩、转格式、轻度水印）
    global_match = (
        (phash_dist <= config.phash_max_distance and dhash_dist <= config.dhash_max_distance and gray_ncc >= config.global_min_gray_ncc)
        or (phash_dist <= 6 and gray_ncc >= 0.85)
    )
    if global_match:
        sim = 0.45 * (1.0 - phash_dist / 64.0) + 0.25 * (1.0 - dhash_dist / 64.0) + 0.30 * max(0.0, gray_ncc)
        detail = f"感知哈希命中（pHash距={phash_dist}/64，dHash距={dhash_dist}/64，全局NCC={gray_ncc:.2f}，疑似缩放/压缩/转格式）"
        if shared_certs:
            detail += f"；证书编号一致: {', '.join(shared_certs)}"
        return ImageMatchPair(
            doc_a=img_a.doc_id,
            doc_b=img_b.doc_id,
            image_a=img_a,
            image_b=img_b,
            match_type="perceptual",
            similarity=round(min(0.995, sim), 4),
            phash_distance=phash_dist,
            dhash_distance=dhash_dist,
            gray_ncc=gray_ncc,
            matched_cert_numbers=shared_certs,
            detail=detail,
        )

    # Tier 3: 局部特征 + RANSAC 几何一致性 + 重叠区 NCC 验证（裁剪、局部复用、较重水印）
    feat_res = _match_by_local_features(fa, fb, config)
    if feat_res is not None:
        sim, inliers, overlap_ncc, is_cropped = feat_res
        m_type = "cropped_or_partial" if is_cropped else "perceptual"
        label = "裁剪/局部复用" if is_cropped else "缩放/水印改图复用"
        detail = (
            f"局部特征几何命中（{label}，RANSAC内点={inliers}，重叠区NCC={overlap_ncc:.2f}）"
        )
        if shared_certs:
            detail += f"；证书编号一致: {', '.join(shared_certs)}"
        return ImageMatchPair(
            doc_a=img_a.doc_id,
            doc_b=img_b.doc_id,
            image_a=img_a,
            image_b=img_b,
            match_type=m_type,
            similarity=sim,
            phash_distance=phash_dist,
            dhash_distance=dhash_dist,
            gray_ncc=gray_ncc,
            feature_inliers=inliers,
            overlap_ncc=overlap_ncc,
            matched_cert_numbers=shared_certs,
            detail=detail,
        )

    # Tier 4: 仅通过 OCR 证书编号命中（例如不同角度翻拍同一证书）
    if shared_certs:
        return ImageMatchPair(
            doc_a=img_a.doc_id,
            doc_b=img_b.doc_id,
            image_a=img_a,
            image_b=img_b,
            match_type="cert_number",
            similarity=0.95,
            phash_distance=phash_dist,
            dhash_distance=dhash_dist,
            gray_ncc=gray_ncc,
            matched_cert_numbers=shared_certs,
            detail=f"证书编号 OCR 精确匹配（{', '.join(shared_certs)}），高风险疑似共用证书",
        )

    return None


def compare_document_images(
    doc_a: DocumentData,
    doc_b: DocumentData,
    feature_cache: Dict[str, _ImageFeatureCache],
    config: CheckConfig,
) -> List[ImageMatchPair]:
    """比对两份文档的所有有效图片。"""
    imgs_a = [img for img in doc_a.active_images if img.image_id in feature_cache]
    imgs_b = [img for img in doc_b.active_images if img.image_id in feature_cache]
    matches: List[ImageMatchPair] = []
    for ia in imgs_a:
        fa = feature_cache[ia.image_id]
        for ib in imgs_b:
            fb = feature_cache[ib.image_id]
            res = compare_image_pair(ia, ib, fa, fb, config)
            if res is not None:
                matches.append(res)
    matches.sort(key=lambda m: (-m.similarity, m.image_a.index, m.image_b.index))
    return matches


_MATCH_TYPE_LABELS = {
    "exact": "完全一致",
    "perceptual": "缩放/压缩/转格式复用",
    "cropped_or_partial": "裁剪/局部复用",
    "cert_number": "证书编号一致",
}


def group_image_matches(
    all_matches: List[ImageMatchPair],
    doc_order: Dict[str, int],
) -> List[ImageDuplicateGroup]:
    """将跨文档图片命中按连通分量聚合成图片重复组（用于并排对照与三方共同重复统计）。"""
    if not all_matches:
        return []

    img_map: Dict[str, ImageItem] = {}
    adj: Dict[str, Set[str]] = defaultdict(set)
    for m in all_matches:
        img_map[m.image_a.image_id] = m.image_a
        img_map[m.image_b.image_id] = m.image_b
        adj[m.image_a.image_id].add(m.image_b.image_id)
        adj[m.image_b.image_id].add(m.image_a.image_id)

    visited: Set[str] = set()
    groups: List[ImageDuplicateGroup] = []

    for start_id in img_map:
        if start_id in visited:
            continue
        comp: Set[str] = set()
        stack = [start_id]
        while stack:
            curr = stack.pop()
            if curr in visited:
                continue
            visited.add(curr)
            comp.add(curr)
            for nb in adj[curr]:
                if nb not in visited:
                    stack.append(nb)

        comp_imgs = sorted(
            [img_map[iid] for iid in comp],
            key=lambda im: (doc_order.get(im.doc_id, 999), im.index),
        )
        doc_ids = sorted(
            {im.doc_id for im in comp_imgs},
            key=lambda d: doc_order.get(d, 999),
        )
        if len(doc_ids) < 2:
            continue

        comp_pairs = [
            m for m in all_matches
            if m.image_a.image_id in comp and m.image_b.image_id in comp
        ]
        sims = [m.similarity for m in comp_pairs] or [1.0]
        raw_types = sorted({m.match_type for m in comp_pairs})
        labels = [_MATCH_TYPE_LABELS.get(t, t) for t in raw_types]
        shared_certs = sorted(
            {c for m in comp_pairs for c in m.matched_cert_numbers}
        )

        # 风险分级
        if shared_certs:
            risk_level = "高风险"
            risk_reason = f"证书编号一致（{', '.join(shared_certs)}），跨标书共用资质/证书"
        elif len(doc_ids) >= 3:
            risk_level = "高风险"
            risk_reason = f"{len(doc_ids)} 份标书出现同一张图片（含压缩/缩放/改图版本），需重点核查是否串标或共用素材"
        elif "cropped_or_partial" in raw_types:
            risk_level = "高风险"
            risk_reason = "检测到明显的裁边/局部复用痕迹，具有较强人为规避查重特征"
        elif max(sims) >= 0.92:
            risk_level = "中风险"
            risk_reason = "两份标书图片高度一致，请并排核对是否为厂家公开宣传图或共用方案/现场图"
        else:
            risk_level = "提示核验"
            risk_reason = "存在较高图像相似度，建议并排人工确认"

        groups.append(
            ImageDuplicateGroup(
                group_id="",
                doc_ids=doc_ids,
                images=comp_imgs,
                match_types=labels,
                avg_similarity=round(sum(sims) / len(sims), 4),
                min_similarity=round(min(sims), 4),
                max_similarity=round(max(sims), 4),
                risk_level=risk_level,
                risk_reason=risk_reason,
                matched_cert_numbers=shared_certs,
                pair_matches=comp_pairs,
            )
        )

    groups.sort(key=lambda g: (-len(g.doc_ids), -g.avg_similarity, g.images[0].index))
    for idx, g in enumerate(groups, start=1):
        g.group_id = f"IG-{idx:02d}"
    return groups
