"""校验标准 4 件套博主风格包（manifest / patterns / oral_style_bank / golden_anchors）。

用法:
    python validate_style_pack.py <style_pack_dir>
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

import yaml

VALID_ARCHETYPES = {
    "solo_deep_knowledge",
    "short_sharp_pain",
    "story_dialogue_reversal",
    "structured_carousel_note",
}
VALID_FORMATS = {
    "solo_teleprompter",
    "multi_role_script",
    "carousel_cards",
}
REQUIRED_FILES = (
    "manifest.yaml",
    "patterns.yaml",
    "oral_style_bank.yaml",
    "golden_anchors.json",
)
HIGH_RISK_PROMISE_PATTERNS = (
    r"保录",
    r"包录",
    r"包过",
    r"100%\s*(?:录取|拿到|通过|稳录)",
    r"白纸黑字写进合同",
    r"不过全退",
)


def _load_yaml(path: Path) -> dict[str, Any]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path.name} 顶层必须是 YAML 映射对象")
    return data


def _load_json(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path.name} 顶层必须是 JSON 对象")
    return data


def validate_style_pack(pack_dir: Path) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []

    if not pack_dir.is_dir():
        return [f"目录不存在: {pack_dir}"], warnings

    for filename in REQUIRED_FILES:
        if not (pack_dir / filename).is_file():
            errors.append(f"缺少必需文件: {filename}")
    if errors:
        return errors, warnings

    try:
        manifest = _load_yaml(pack_dir / "manifest.yaml")
        patterns = _load_yaml(pack_dir / "patterns.yaml")
        oral = _load_yaml(pack_dir / "oral_style_bank.yaml")
        golden = _load_json(pack_dir / "golden_anchors.json")
    except Exception as exc:
        return [f"文件解析失败: {exc}"], warnings

    # 1. 校验 manifest.yaml
    pack_id = str(manifest.get("pack_id") or "")
    if not re.fullmatch(r"[a-z0-9_]+", pack_id):
        errors.append("manifest.yaml: pack_id 必须为非空小写字母/数字/下划线")
    if not str(manifest.get("display_name") or "").strip():
        errors.append("manifest.yaml: 缺少 display_name")
    archetype = manifest.get("archetype")
    if archetype not in VALID_ARCHETYPES:
        errors.append(f"manifest.yaml: archetype 无效 ({archetype})，可选: {sorted(VALID_ARCHETYPES)}")
    format_type = manifest.get("format_type")
    if format_type not in VALID_FORMATS:
        errors.append(f"manifest.yaml: format_type 无效 ({format_type})，可选: {sorted(VALID_FORMATS)}")

    length_policy = manifest.get("length_policy")
    if not isinstance(length_policy, dict):
        errors.append("manifest.yaml: 缺少 length_policy 配置")
    else:
        min_c = length_policy.get("min_chars")
        tmin = length_policy.get("target_min_chars")
        tmax = length_policy.get("target_max_chars")
        max_c = length_policy.get("max_chars")
        if not all(isinstance(v, int) and v > 0 for v in (min_c, tmin, tmax, max_c)):
            errors.append("manifest.yaml: length_policy 字数边界必须为正整数")
        elif not (min_c <= tmin <= tmax <= max_c):
            errors.append("manifest.yaml: 字数边界需满足 min_chars <= target_min_chars <= target_max_chars <= max_chars")

    forbidden_terms = manifest.get("forbidden_identity_terms")
    if not isinstance(forbidden_terms, list) or not [t for t in forbidden_terms if isinstance(t, str) and t.strip()]:
        errors.append("manifest.yaml: forbidden_identity_terms 至少需包含 1 个原博主防串台词")
        forbidden_terms = []
    else:
        forbidden_terms = [t.strip() for t in forbidden_terms if isinstance(t, str) and t.strip()]

    # 2. 校验 patterns.yaml
    architectures = patterns.get("architectures")
    if not isinstance(architectures, list) or len(architectures) < 3:
        errors.append("patterns.yaml: architectures 至少需提炼 3 套主干架构")
        arch_ids: set[str] = set()
    else:
        arch_ids = set()
        for idx, item in enumerate(architectures):
            if not isinstance(item, dict):
                errors.append(f"patterns.yaml: architectures[{idx}] 格式错误")
                continue
            aid = str(item.get("id") or "").strip()
            if not aid:
                errors.append(f"patterns.yaml: architectures[{idx}] 缺少 id")
            else:
                arch_ids.add(aid)
            if not isinstance(item.get("stages"), list) or len(item["stages"]) < 3:
                errors.append(f"patterns.yaml: architectures[{idx}] ({aid}) stages 至少需 3 步")

    hooks = patterns.get("hooks")
    if not isinstance(hooks, list) or len(hooks) < 3:
        errors.append("patterns.yaml: hooks 至少需提炼 3 种开头钩子")
    bridges = patterns.get("bridges")
    if not isinstance(bridges, list) or len(bridges) < 2:
        errors.append("patterns.yaml: bridges 至少需提炼 2 种承接/切入方式")

    # 3. 校验 oral_style_bank.yaml
    slots = oral.get("transition_slots")
    min_slots = 6 if archetype == "solo_deep_knowledge" else 4
    if not isinstance(slots, list) or len(slots) < min_slots:
        errors.append(f"oral_style_bank.yaml: {archetype} 原型至少需 {min_slots} 个 transition_slots")
    else:
        for idx, slot in enumerate(slots):
            phrases = slot.get("phrases") if isinstance(slot, dict) else None
            if not isinstance(phrases, list) or len(phrases) < 3:
                errors.append(f"oral_style_bank.yaml: transition_slots[{idx}] 至少需 3 个可轮换短语")

    moves = oral.get("cadence_moves") or oral.get("xiaolin_cadence_moves")
    if not isinstance(moves, list) or len(moves) < 3:
        errors.append("oral_style_bank.yaml: cadence_moves 至少需 3 个节奏微动作")

    pairs = oral.get("written_to_oral_pairs")
    if not isinstance(pairs, list) or len(pairs) < 6:
        errors.append("oral_style_bank.yaml: written_to_oral_pairs 至少需 6 组书面转口语对照")

    # 4. 校验 golden_anchors.json（含防串台 & 高危违禁词扫描）
    anchors = golden.get("anchors")
    if not isinstance(anchors, list) or len(anchors) < 2:
        errors.append("golden_anchors.json: anchors 至少需 2 篇完整黄金示范稿")
    else:
        max_title = (length_policy or {}).get("max_title_chars", 20) if isinstance(length_policy, dict) else 20
        for idx, anchor in enumerate(anchors):
            if not isinstance(anchor, dict):
                errors.append(f"golden_anchors.json: anchors[{idx}] 格式错误")
                continue
            aid = str(anchor.get("anchor_id") or f"anchor_{idx}")
            title = str(anchor.get("title") or "").strip()
            body = str(anchor.get("body") or "").strip()
            if not title or not body:
                errors.append(f"golden_anchors.json: {aid} 缺少 title 或 body")
                continue
            if len(title) > max_title:
                warnings.append(f"golden_anchors.json: {aid} 标题长度 {len(title)} 超过建议上限 {max_title} 字")
            if isinstance(length_policy, dict) and isinstance(length_policy.get("min_chars"), int):
                body_len = len(re.sub(r"\s+", "", body))
                if body_len < length_policy["min_chars"] or body_len > length_policy["max_chars"]:
                    warnings.append(
                        f"golden_anchors.json: {aid} 正文字数 {body_len} 超出 manifest 区间 "
                        f"[{length_policy['min_chars']}, {length_policy['max_chars']}]"
                    )
            anchor_arch = anchor.get("architecture_id")
            if anchor_arch and arch_ids and anchor_arch not in arch_ids:
                errors.append(f"golden_anchors.json: {aid} 引用的 architecture_id '{anchor_arch}' 不在 patterns.yaml 中")

            # 防串台检查：黄金样稿严禁出现原博主禁词
            combined = f"{title}\n{body}"
            for term in forbidden_terms:
                if term in combined:
                    errors.append(f"防串台违规: golden_anchors.json ({aid}) 中出现了原博主禁词 '{term}'")
            # 高危保录承诺检查
            for pat in HIGH_RISK_PROMISE_PATTERNS:
                if re.search(pat, combined):
                    errors.append(f"高危违规话术: golden_anchors.json ({aid}) 命中保录/绝对化规则 '{pat}'")

    endings = golden.get("topic_specific_ending_examples")
    if not isinstance(endings, list) or len(endings) < 3:
        errors.append("golden_anchors.json: topic_specific_ending_examples 至少需 3 组一题一收尾示范")

    # 额外检查 oral_style_bank 是否混入原博主身份词
    oral_text = json.dumps(oral, ensure_ascii=False)
    for term in forbidden_terms:
        if term in oral_text:
            errors.append(f"防串台违规: oral_style_bank.yaml 中混入了原博主禁词 '{term}'")

    return errors, warnings


def main() -> int:
    if len(sys.argv) != 2:
        print("用法: python validate_style_pack.py <style_pack_dir>", file=sys.stderr)
        return 2
    pack_dir = Path(sys.argv[1]).resolve()
    errors, warnings = validate_style_pack(pack_dir)
    print(f"Style Pack 校验目标: {pack_dir}")
    for w in warnings:
        print(f"  [WARN] {w}")
    for e in errors:
        print(f"  [FAIL] {e}")
    if errors:
        print(f"校验未通过: {len(errors)} 个错误, {len(warnings)} 条警告")
        return 1
    print(f"校验通过 (OK): 0 错误, {len(warnings)} 条警告")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
