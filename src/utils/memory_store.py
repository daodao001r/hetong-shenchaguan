from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from threading import Lock
from typing import Any

from src.services.config_store import load_env_settings
from src.utils.file_store import MEMORY_DB_DIR, MEMORY_FILE, PROFILE_FILE, ensure_app_files

_MEMORY_EXECUTOR = ThreadPoolExecutor(max_workers=1)
_MEM0_INSTANCE: Any | None = None
_MEM0_SIGNATURE: tuple[str, ...] | None = None
_MEM0_LOCK = Lock()
_MEM0_LAST_ERROR = ""
_MEM0_STATUS = {
    "initialized": False,
    "memory_db_path": str(MEMORY_DB_DIR),
    "recent_hit_count": 0,
    "last_write_result": "暂无写入记录",
    "last_init_result": "尚未初始化",
}


def load_personal_memory() -> list[dict[str, Any]]:
    ensure_app_files()
    try:
        return json.loads(MEMORY_FILE.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return []


def save_memory_entry(profile_summary: str, preferences: dict[str, Any]) -> None:
    memory = load_personal_memory()
    memory.append(
        {
            "timestamp": datetime.now().isoformat(timespec="seconds"),
            "profile_summary": profile_summary,
            "preferences": preferences,
        }
    )
    MEMORY_FILE.write_text(
        json.dumps(memory[-30:], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def build_memory_context(limit: int = 3) -> str:
    memory = load_personal_memory()
    if not memory:
        return "暂无历史记忆。"

    recent_entries = memory[-limit:]
    context_blocks: list[str] = []
    for index, entry in enumerate(recent_entries, start=1):
        preferences = entry.get("preferences", {})
        file_names = preferences.get("file_names") or []
        summary_excerpt = preferences.get("summary_excerpt", "")
        focus_points = preferences.get("focus_points", "")
        context_blocks.append(
            "\n".join(
                [
                    f"历史记录{index}",
                    f"时间：{entry.get('timestamp', '')}",
                    f"文件：{', '.join(file_names) if file_names else preferences.get('file_name', '')}",
                    f"画像摘要：{entry.get('profile_summary', '')}",
                    f"关注点：{focus_points}",
                    f"上次结论摘要：{summary_excerpt}",
                ]
            ).strip()
        )
    return "\n\n".join(context_blocks).strip()


def _build_mem0_signature(runtime_settings: dict[str, str]) -> tuple[str, ...]:
    return (
        runtime_settings.get("GPT_BASE_URL", ""),
        runtime_settings.get("GPT_API_KEY", ""),
        runtime_settings.get("GPT_MODEL", ""),
    )


def _build_mem0_config(runtime_settings: dict[str, str]) -> dict[str, Any]:
    gpt_base_url = runtime_settings.get("GPT_BASE_URL", "").strip()
    gpt_api_key = runtime_settings.get("GPT_API_KEY", "").strip()
    gpt_model = runtime_settings.get("GPT_MODEL", "").strip() or "gpt-5.5"
    return {
        "vector_store": {
            "provider": "chroma",
            "config": {
                "collection_name": "legalshield_local_memory",
                "path": str(MEMORY_DB_DIR),
            },
        },
        "llm": {
            "provider": "openai",
            "config": {
                "model": gpt_model,
                "temperature": 0.0,
                "api_key": gpt_api_key,
                "openai_base_url": gpt_base_url,
            },
        },
        "embedder": {
            "provider": "huggingface",
            "config": {
                "model": "sentence-transformers/all-MiniLM-L6-v2",
            },
        },
    }


def get_mem0_status() -> dict[str, Any]:
    with _MEM0_LOCK:
        return dict(_MEM0_STATUS)


def init_local_mem0(runtime_settings: dict[str, str] | None = None) -> tuple[Any | None, str]:
    global _MEM0_INSTANCE, _MEM0_LAST_ERROR, _MEM0_SIGNATURE
    ensure_app_files()
    current_settings = runtime_settings or load_env_settings()
    signature = _build_mem0_signature(current_settings)

    if not signature[0] or not signature[1]:
        with _MEM0_LOCK:
            _MEM0_STATUS["initialized"] = False
            _MEM0_STATUS["last_init_result"] = "Mem0 未初始化：缺少 GPT_BASE_URL 或 GPT_API_KEY。"
        return None, "Mem0 未初始化：缺少 GPT_BASE_URL 或 GPT_API_KEY。"

    with _MEM0_LOCK:
        if _MEM0_INSTANCE is not None and _MEM0_SIGNATURE == signature:
            return _MEM0_INSTANCE, ""

        try:
            from mem0 import Memory

            _MEM0_INSTANCE = Memory.from_config(_build_mem0_config(current_settings))
            _MEM0_SIGNATURE = signature
            _MEM0_LAST_ERROR = ""
            _MEM0_STATUS["initialized"] = True
            _MEM0_STATUS["last_init_result"] = "初始化成功"
            _MEM0_STATUS["memory_db_path"] = str(MEMORY_DB_DIR)
            return _MEM0_INSTANCE, ""
        except Exception as exc:
            _MEM0_INSTANCE = None
            _MEM0_SIGNATURE = None
            _MEM0_LAST_ERROR = f"Mem0/Chroma 初始化失败：{exc}"
            _MEM0_STATUS["initialized"] = False
            _MEM0_STATUS["last_init_result"] = _MEM0_LAST_ERROR
            return None, _MEM0_LAST_ERROR


def search_past_experience(
    text: str,
    runtime_settings: dict[str, str] | None = None,
    limit: int = 5,
) -> str:
    memory, error = init_local_mem0(runtime_settings)
    if memory is None:
        return error or "Mem0 当前不可用，已自动降级。"

    query_excerpt = (text or "").strip()[:500]
    if not query_excerpt:
        return "暂无可检索的合同文本。"

    search_query = (
        "请检索以往同类合同的常见违约倒挂风险、我们的修改习惯、谈判共同点，并参考以下新合同片段：\n"
        f"{query_excerpt}"
    )

    try:
        results = memory.search(
            search_query,
            user_id="legalshield_desktop",
            limit=limit,
        )
    except Exception as exc:
        return f"Mem0 检索失败，已自动降级：{exc}"

    if isinstance(results, dict):
        memories = results.get("results") or []
    elif isinstance(results, list):
        memories = results
    else:
        memories = []

    if not memories:
        with _MEM0_LOCK:
            _MEM0_STATUS["recent_hit_count"] = 0
        return "暂无历史经验命中。"

    with _MEM0_LOCK:
        _MEM0_STATUS["recent_hit_count"] = len(memories)

    lines = ["本地跨会话记忆命中："]
    for index, item in enumerate(memories, start=1):
        if isinstance(item, dict):
            memory_text = (
                item.get("memory")
                or item.get("text")
                or item.get("content")
                or json.dumps(item, ensure_ascii=False)
            )
            metadata = item.get("metadata") or {}
        else:
            memory_text = str(item)
            metadata = {}
        file_name = metadata.get("file_name") or metadata.get("file_names") or ""
        lines.append(f"{index}. {memory_text}")
        if file_name:
            lines.append(f"   来源文件：{file_name}")
    return "\n".join(lines).strip()


def store_contract_insights(
    summary: str,
    metadata: dict[str, Any],
    runtime_settings: dict[str, str] | None = None,
) -> None:
    memory, error = init_local_mem0(runtime_settings)
    if memory is None or not summary.strip():
        return

    content = (
        "请记住以下合同审查经验，用于后续检索同类合同风险、修改偏好和常见争议模式：\n"
        f"{summary.strip()}"
    )

    def _worker() -> None:
        try:
            memory.add(
                content,
                user_id="legalshield_desktop",
                metadata=metadata,
            )
            with _MEM0_LOCK:
                _MEM0_STATUS["last_write_result"] = (
                    f"写入成功：{metadata.get('file_name') or '未命名文件'}"
                )
        except Exception:
            with _MEM0_LOCK:
                _MEM0_STATUS["last_write_result"] = "写入失败"
            return

    with _MEM0_LOCK:
        _MEM0_STATUS["last_write_result"] = (
            f"写入队列中：{metadata.get('file_name') or '未命名文件'}"
        )
    _MEMORY_EXECUTOR.submit(_worker)


def load_user_profile() -> str:
    ensure_app_files()
    return PROFILE_FILE.read_text(encoding="utf-8")


def save_user_profile(profile_text: str) -> None:
    ensure_app_files()
    PROFILE_FILE.write_text(profile_text.strip(), encoding="utf-8")
