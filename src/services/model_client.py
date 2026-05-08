from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any

import requests

from src.prompts.templates import (
    MODEL_ROLE_PROMPTS,
    build_model_messages,
    build_revision_messages,
    build_summary_messages,
)


@dataclass
class ModelConfig:
    display_name: str
    model_name: str
    base_url: str
    api_key: str
    api_style: str = "chat_completions"
    temperature: float = 0.2
    timeout: int = 240
    max_retries: int = 1


def _normalize_api_url(base_url: str, api_style: str) -> str:
    clean_url = base_url.strip().rstrip("/")
    if clean_url.endswith("/chat/completions") or clean_url.endswith("/responses"):
        return clean_url
    if api_style == "responses" and clean_url.endswith("/v1"):
        return f"{clean_url}/responses"
    if clean_url.endswith("/v1"):
        return f"{clean_url}/chat/completions"
    if api_style == "responses":
        return f"{clean_url}/v1/responses"
    return f"{clean_url}/v1/chat/completions"


def _extract_text(payload: dict[str, Any]) -> str:
    output_text = payload.get("output_text")
    if isinstance(output_text, str) and output_text.strip():
        return output_text.strip()

    output = payload.get("output") or []
    if output:
        parts: list[str] = []
        for item in output:
            if not isinstance(item, dict):
                continue
            for content in item.get("content") or []:
                if isinstance(content, dict):
                    text = content.get("text")
                    if isinstance(text, str) and text.strip():
                        parts.append(text.strip())
        if parts:
            return "\n".join(parts).strip()

    choices = payload.get("choices") or []
    if not choices:
        return "模型未返回有效结果。"
    message = choices[0].get("message") or {}
    content = message.get("content")
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts = [
            item.get("text", "")
            for item in content
            if isinstance(item, dict) and item.get("type") in {"text", "output_text"}
        ]
        return "\n".join(parts).strip()
    return str(content).strip()


def _build_responses_input(messages: list[dict[str, str]]) -> list[dict[str, Any]]:
    return [
        {
            "role": message["role"],
            "content": [
                {
                    "type": "input_text",
                    "text": message["content"],
                }
            ],
        }
        for message in messages
    ]


def call_model(config: ModelConfig, messages: list[dict[str, str]]) -> str:
    if not config.base_url or not config.api_key or not config.model_name:
        return f"{config.display_name} 未配置完整的 Base URL / API Key / Model。"

    json_payload: dict[str, Any]
    if config.api_style == "responses":
        json_payload = {
            "model": config.model_name,
            "input": _build_responses_input(messages),
            "temperature": config.temperature,
        }
    else:
        json_payload = {
            "model": config.model_name,
            "messages": messages,
            "temperature": config.temperature,
        }

    last_error: Exception | None = None
    for attempt in range(config.max_retries + 1):
        try:
            response = requests.post(
                _normalize_api_url(config.base_url, config.api_style),
                headers={
                    "Authorization": f"Bearer {config.api_key}",
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                },
                json=json_payload,
                timeout=config.timeout,
            )
            response.raise_for_status()
            return _extract_text(response.json())
        except requests.exceptions.ReadTimeout as exc:
            last_error = exc
            if attempt >= config.max_retries:
                break
        except Exception:
            raise

    raise RuntimeError(
        f"{config.display_name} 请求超时，已等待 {config.timeout} 秒。建议增大超时后重试。"
    ) from last_error


async def run_parallel_reviews(
    configs: dict[str, ModelConfig],
    redacted_text: str,
    user_profile: str = "",
    memory_context: str = "",
) -> dict[str, str]:
    loop = asyncio.get_running_loop()
    executor = ThreadPoolExecutor(max_workers=3)

    try:
        futures = {
            config.display_name: loop.run_in_executor(
                executor,
                call_model,
                config,
                build_model_messages(
                    MODEL_ROLE_PROMPTS[prompt_key],
                    redacted_text,
                    user_profile,
                    memory_context,
                ),
            )
            for prompt_key, config in [
                ("gpt", configs["gpt"]),
                ("claude", configs["claude"]),
                ("gemini", configs["gemini"]),
            ]
        }
        results = await asyncio.gather(*futures.values(), return_exceptions=True)
        normalized: dict[str, str] = {}
        for label, result in zip(futures.keys(), results):
            if isinstance(result, Exception):
                normalized[label] = f"{label} 调用失败：{result}"
            else:
                normalized[label] = result
        return normalized
    finally:
        executor.shutdown(wait=False, cancel_futures=True)


def summarize_reviews(
    summary_config: ModelConfig,
    redacted_text: str,
    user_profile: str,
    model_outputs: dict[str, str],
    memory_context: str = "",
) -> str:
    messages = build_summary_messages(
        redacted_text,
        user_profile,
        model_outputs,
        memory_context,
    )
    return call_model(summary_config, messages)


def generate_revision_draft(
    summary_config: ModelConfig,
    redacted_text: str,
    user_profile: str,
    summary_output: str,
    memory_context: str = "",
) -> str:
    messages = build_revision_messages(
        redacted_text,
        user_profile,
        summary_output,
        memory_context,
    )
    return call_model(summary_config, messages)


def test_model_connection(config: ModelConfig) -> dict[str, str]:
    try:
        response_text = call_model(
            config,
            [
                {
                    "role": "system",
                    "content": "你是接口连通性测试助手。",
                },
                {
                    "role": "user",
                    "content": "如果接口可用，请只回复：OK",
                },
            ],
        )
        is_success = (
            "未配置完整" not in response_text
            and "调用失败" not in response_text
            and bool(response_text.strip())
        )
        return {
            "模型": config.display_name,
            "状态": "成功" if is_success else "异常",
            "返回": response_text[:160],
        }
    except Exception as exc:
        return {
            "模型": config.display_name,
            "状态": "异常",
            "返回": str(exc)[:160],
        }
