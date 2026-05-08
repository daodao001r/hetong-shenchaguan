from __future__ import annotations

import re


def desensitize_text(text: str) -> tuple[str, dict[str, str]]:
    patterns = [
        (r"(?:人民币|￥|¥)?\s?\d{3,}(?:,\d{3})*(?:\.\d+)?(?:元|万元|亿元)?", "AMOUNT"),
        (r"[A-Z][A-Za-z0-9&.,\s]{2,}(?:Company|Ltd|LLC|Inc)\b", "COMPANY"),
        (r"[\u4e00-\u9fa5]{2,8}(?:有限公司|集团|公司)", "COMPANY"),
        (r"(?:(?:法定代表人|联系人|签约代表|授权代表|委托代理人)[：: ]*)([\u4e00-\u9fa5]{2,4})", "PERSON"),
    ]
    placeholder_map: dict[str, str] = {}
    counters = {"AMOUNT": 0, "COMPANY": 0, "PERSON": 0}
    redacted_text = text

    for pattern, label in patterns:
        seen_matches: dict[str, str] = {}

        def _replace(match: re.Match[str]) -> str:
            original = match.group(1) if label == "PERSON" and match.lastindex else match.group(0)
            if len(original.strip()) < 2:
                return match.group(0)
            if original in seen_matches:
                placeholder = seen_matches[original]
                if label == "PERSON" and match.lastindex:
                    return match.group(0).replace(original, placeholder)
                return placeholder
            counters[label] += 1
            placeholder = f"{label}_{counters[label]}"
            seen_matches[original] = placeholder
            placeholder_map[placeholder] = original
            if label == "PERSON" and match.lastindex:
                return match.group(0).replace(original, placeholder)
            return placeholder

        redacted_text = re.sub(pattern, _replace, redacted_text)

    return redacted_text, placeholder_map


def restore_text(text: str, placeholder_map: dict[str, str]) -> str:
    restored = text
    for placeholder, original in sorted(
        placeholder_map.items(),
        key=lambda item: len(item[0]),
        reverse=True,
    ):
        restored = restored.replace(placeholder, original)
    return restored
