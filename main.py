from __future__ import annotations

import asyncio
import re
from dataclasses import replace
from datetime import datetime
from typing import Any

import pandas as pd
import streamlit as st

from src.services.config_store import load_env_settings, save_env_settings
from src.services.document_processor import (
    build_combined_document_text,
    parse_uploaded_documents,
)
from src.services.export_service import (
    build_analysis_docx,
    build_results_zip,
    build_revision_docx,
    sanitize_file_basename,
)
from src.services.model_client import (
    ModelConfig,
    generate_revision_draft,
    run_parallel_reviews,
    summarize_reviews,
    test_model_connection,
)
from src.utils.file_store import OUTPUT_DIR, ensure_app_files
from src.utils.memory_store import (
    build_memory_context,
    init_local_mem0,
    load_user_profile,
    search_past_experience,
    save_memory_entry,
    save_user_profile,
    store_contract_insights,
)
from src.utils.privacy import desensitize_text, restore_text


st.set_page_config(page_title="合同审查官", layout="wide")

DEFAULT_BASE_URL = "https://www.aidaodao.top"
DEFAULT_SETTINGS = {
    "GEMINI_BASE_URL": DEFAULT_BASE_URL,
    "GEMINI_API_KEY": "",
    "GEMINI_MODEL": "gemini-3.1-pro-preview",
    "GEMINI_API_STYLE": "chat_completions",
    "GEMINI_TIMEOUT": "240",
    "GEMINI_MAX_RETRIES": "1",
    "CLAUDE_BASE_URL": DEFAULT_BASE_URL,
    "CLAUDE_API_KEY": "",
    "CLAUDE_MODEL": "claude-opus-4-7",
    "CLAUDE_API_STYLE": "chat_completions",
    "CLAUDE_TIMEOUT": "240",
    "CLAUDE_MAX_RETRIES": "1",
    "GPT_BASE_URL": DEFAULT_BASE_URL,
    "GPT_API_KEY": "",
    "GPT_MODEL": "gpt-5.5",
    "GPT_API_STYLE": "responses",
    "GPT_TIMEOUT": "420",
    "GPT_MAX_RETRIES": "1",
    "SUMMARY_BASE_URL": DEFAULT_BASE_URL,
    "SUMMARY_API_KEY": "",
    "SUMMARY_MODEL": "gemini-3.1-pro-preview",
    "SUMMARY_API_STYLE": "chat_completions",
    "SUMMARY_TIMEOUT": "300",
    "SUMMARY_MAX_RETRIES": "1",
}
MODEL_LABELS = {
    "gpt": "GPT-5.5",
    "claude": "Claude Opus 4.7",
    "gemini": "Gemini 3.1 Pro Preview",
    "summary": "汇总模型",
}
SUMMARY_TIMEOUT_CAP = 180
REVISION_TIMEOUT_CAP = 120


def execute_async_review(
    configs: dict[str, ModelConfig],
    redacted_text: str,
    user_profile: str,
    memory_context: str,
) -> dict[str, str]:
    try:
        return asyncio.run(
            run_parallel_reviews(configs, redacted_text, user_profile, memory_context)
        )
    except RuntimeError:
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(
                run_parallel_reviews(configs, redacted_text, user_profile, memory_context)
            )
        finally:
            loop.close()


def extract_risk_score(text: str) -> int | None:
    match = re.search(r"风险(?:评分|系数)[^\d]{0,8}(\d{1,3})", text)
    if not match:
        return None
    value = int(match.group(1))
    return max(0, min(value, 100))


def build_model_configs(settings: dict[str, Any]) -> dict[str, ModelConfig]:
    return {
        "gpt": ModelConfig(
            display_name=MODEL_LABELS["gpt"],
            base_url=settings["GPT_BASE_URL"],
            api_key=settings["GPT_API_KEY"],
            model_name=settings["GPT_MODEL"],
            api_style=settings["GPT_API_STYLE"],
            timeout=int(settings["GPT_TIMEOUT"]),
            max_retries=int(settings["GPT_MAX_RETRIES"]),
        ),
        "claude": ModelConfig(
            display_name=MODEL_LABELS["claude"],
            base_url=settings["CLAUDE_BASE_URL"],
            api_key=settings["CLAUDE_API_KEY"],
            model_name=settings["CLAUDE_MODEL"],
            api_style=settings["CLAUDE_API_STYLE"],
            timeout=int(settings["CLAUDE_TIMEOUT"]),
            max_retries=int(settings["CLAUDE_MAX_RETRIES"]),
        ),
        "gemini": ModelConfig(
            display_name=MODEL_LABELS["gemini"],
            base_url=settings["GEMINI_BASE_URL"],
            api_key=settings["GEMINI_API_KEY"],
            model_name=settings["GEMINI_MODEL"],
            api_style=settings["GEMINI_API_STYLE"],
            timeout=int(settings["GEMINI_TIMEOUT"]),
            max_retries=int(settings["GEMINI_MAX_RETRIES"]),
        ),
        "summary": ModelConfig(
            display_name=MODEL_LABELS["summary"],
            base_url=settings["SUMMARY_BASE_URL"],
            api_key=settings["SUMMARY_API_KEY"],
            model_name=settings["SUMMARY_MODEL"],
            api_style=settings["SUMMARY_API_STYLE"],
            timeout=int(settings["SUMMARY_TIMEOUT"]),
            max_retries=int(settings["SUMMARY_MAX_RETRIES"]),
        ),
    }


def with_timeout_cap(config: ModelConfig, timeout_cap: int, retry_cap: int = 0) -> ModelConfig:
    return replace(
        config,
        timeout=min(config.timeout, timeout_cap),
        max_retries=min(config.max_retries, retry_cap),
    )


def build_upload_signature(uploaded_files) -> tuple[tuple[str, int], ...]:
    return tuple((file.name, int(getattr(file, "size", 0) or 0)) for file in uploaded_files)


def clear_cached_audit_results() -> None:
    st.session_state.pop("audit_results", None)
    st.session_state.pop("audit_result_signature", None)


def auto_save_results_to_disk(
    safe_basename: str,
    export_files: list[tuple[str, bytes]],
    zip_bytes: bytes,
    zip_file_name: str,
) -> tuple[str, list[str]]:
    run_dir_name = f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{safe_basename}"
    run_dir = OUTPUT_DIR / run_dir_name
    run_dir.mkdir(parents=True, exist_ok=True)

    saved_paths: list[str] = []
    for file_name, file_bytes in export_files:
        file_path = run_dir / file_name
        file_path.write_bytes(file_bytes)
        saved_paths.append(str(file_path))

    if zip_bytes and zip_file_name:
        zip_path = run_dir / zip_file_name
        zip_path.write_bytes(zip_bytes)
        saved_paths.append(str(zip_path))

    return str(run_dir), saved_paths


def render_cached_audit_results(result_bundle: dict[str, Any]) -> None:
    stage_message = result_bundle.get("stage_message", {})
    stage_text = stage_message.get("text", "")
    stage_level = stage_message.get("level", "info")
    if stage_text:
        message_renderer = getattr(st, stage_level, st.info)
        message_renderer(stage_text)

    st.caption("当前展示的是本次审核已缓存结果，点击下载后页面刷新也会保留。")
    saved_output_dir = result_bundle.get("saved_output_dir", "")
    if saved_output_dir:
        st.success(f"本次结果已自动落盘到：`{saved_output_dir}`")
        saved_file_paths = result_bundle.get("saved_file_paths", [])
        if saved_file_paths:
            with st.expander("查看自动落盘文件列表"):
                for file_path in saved_file_paths:
                    st.code(file_path)

    file_info_df = pd.DataFrame(result_bundle.get("file_info_rows", []))
    if not file_info_df.empty:
        st.subheader("已解析文件")
        st.dataframe(file_info_df, use_container_width=True, hide_index=True)

    score_df = pd.DataFrame(result_bundle.get("score_rows", []))
    st.subheader("合规性打分")
    st.dataframe(score_df, use_container_width=True, hide_index=True)

    restored_outputs = result_bundle.get("restored_outputs", {})
    col1, col2, col3 = st.columns(3)
    with col1:
        st.subheader(MODEL_LABELS["gpt"])
        st.markdown(restored_outputs.get(MODEL_LABELS["gpt"], "暂无结果"))
    with col2:
        st.subheader(MODEL_LABELS["claude"])
        st.markdown(restored_outputs.get(MODEL_LABELS["claude"], "暂无结果"))
    with col3:
        st.subheader(MODEL_LABELS["gemini"])
        st.markdown(restored_outputs.get(MODEL_LABELS["gemini"], "暂无结果"))

    st.subheader("终审汇总报告")
    if result_bundle.get("summary_error"):
        st.error(f"终审汇总失败：{result_bundle['summary_error']}")
    else:
        st.markdown(result_bundle.get("summary_output") or "暂无终审结果")

    st.subheader("修订版导出")
    if result_bundle.get("revision_error"):
        st.error(f"修订版生成失败：{result_bundle['revision_error']}")
    elif result_bundle.get("revision_output"):
        st.markdown(result_bundle["revision_output"])

    st.subheader("结果下载")
    if result_bundle.get("export_error"):
        st.error(f"导出失败：{result_bundle['export_error']}")
    else:
        export_files = result_bundle.get("export_files", [])
        for index, (file_name, file_bytes) in enumerate(export_files):
            st.download_button(
                label=f"下载 {file_name}",
                data=file_bytes,
                file_name=file_name,
                mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                use_container_width=True,
                key=f"download_{index}_{file_name}",
            )
        zip_bytes = result_bundle.get("zip_bytes")
        zip_file_name = result_bundle.get("zip_file_name")
        if zip_bytes and zip_file_name:
            st.download_button(
                "下载全部结果 ZIP",
                data=zip_bytes,
                file_name=zip_file_name,
                mime="application/zip",
                use_container_width=True,
                key="download_all_results_zip",
            )

    with st.expander("查看提取后的原始文本"):
        st.text_area("文书文本", result_bundle.get("original_text", ""), height=360)


def merge_settings_with_defaults() -> dict[str, str]:
    loaded_settings = load_env_settings()
    merged_settings = DEFAULT_SETTINGS.copy()
    for key, value in loaded_settings.items():
        if value:
            merged_settings[key] = value
    return merged_settings


def run_connectivity_checks(configs: dict[str, ModelConfig]) -> list[dict[str, str]]:
    return [
        test_model_connection(configs["gpt"]),
        test_model_connection(configs["claude"]),
        test_model_connection(configs["gemini"]),
        test_model_connection(configs["summary"]),
    ]


def get_shared_api_key(settings: dict[str, str]) -> str:
    for key_name in ("GPT_API_KEY", "CLAUDE_API_KEY", "GEMINI_API_KEY", "SUMMARY_API_KEY"):
        if settings.get(key_name):
            return settings[key_name]
    return ""


def apply_shared_api_key(settings: dict[str, str], shared_api_key: str) -> dict[str, str]:
    settings["GPT_API_KEY"] = shared_api_key
    settings["CLAUDE_API_KEY"] = shared_api_key
    settings["GEMINI_API_KEY"] = shared_api_key
    settings["SUMMARY_API_KEY"] = shared_api_key
    return settings


def render_sidebar() -> tuple[dict[str, str], str, bool, str]:
    env_settings = merge_settings_with_defaults()
    profile_text = load_user_profile()
    focus_anchor = st.session_state.get("focus_anchor", "")
    shared_api_key = get_shared_api_key(env_settings)

    with st.sidebar:
        st.header("快速设置")
        st.caption("左侧已精简为单一密钥模式，默认使用预设模型与中转站配置。")
        st.markdown("[前往 AI 供电站 获取或管理 API Key](https://www.aidaodao.top/)")
        shared_api_key = st.text_input(
            "统一 API Key",
            shared_api_key,
            type="password",
            help="这个 Key 会同时用于 GPT、Claude、Gemini 和汇总模型。",
        )
        env_settings = apply_shared_api_key(env_settings, shared_api_key)

        profile_text = st.text_area(
            "用户画像 / Vector Profile",
            profile_text,
            height=220,
            help="建议写入客户行业、合作偏好、关注条款、历史争议点等背景信息。",
        )
        focus_anchor = st.text_area(
            "本次重点关注 / 记忆锚点",
            focus_anchor,
            height=120,
            help="例如：重点看补充协议是否推翻主合同、付款条件是否以前后附件为准、违约责任是否倒挂。",
        )
        st.session_state["focus_anchor"] = focus_anchor
        enable_desensitization = st.toggle("上传前先做本地脱敏", value=True)

        save_env_settings(env_settings)
        save_user_profile(profile_text)

        st.divider()
        st.subheader("接口测试")
        if st.button("测试当前 API 连通性", use_container_width=True):
            with st.spinner("正在测试统一 API Key 对 4 个模型的连通性..."):
                st.session_state["api_test_results"] = run_connectivity_checks(
                    build_model_configs(env_settings)
                )

        if st.session_state.get("api_test_results"):
            st.dataframe(
                pd.DataFrame(st.session_state["api_test_results"]),
                use_container_width=True,
                hide_index=True,
            )

    return env_settings, profile_text, enable_desensitization, focus_anchor


def main() -> None:
    ensure_app_files()
    settings, profile_text, enable_desensitization, focus_anchor = render_sidebar()
    configs = build_model_configs(settings)
    memory_context = build_memory_context()
    mem0_status = ""

    st.title("合同审查官")
    st.caption("使用全世界最聪明的三个大脑，帮你从不同角度分析法律合同文件。")
    st.info(
        "系统会同时调用 3 个擅长方向不同的大模型：一个偏商业逻辑，一个偏法律严谨性，一个偏长文本理解，最后再由汇总模型统一给出终审建议。"
    )
    st.markdown(
        f"**当前使用模型**：`{MODEL_LABELS['gpt']}`、`{MODEL_LABELS['claude']}`、`{MODEL_LABELS['gemini']}`，最终由`{MODEL_LABELS['summary']}`完成汇总结论。"
    )
    model_col, scenario_col, risk_col = st.columns(3)
    with model_col:
        st.markdown(
            f"""
### 三大模型分工
- `{MODEL_LABELS['gpt']}`：
  商业逻辑、交易结构、付款闭环
- `{MODEL_LABELS['claude']}`：
  法律严谨性、责任边界、条款漏洞
- `{MODEL_LABELS['gemini']}`：
  长文本理解、多文件上下文、前后冲突识别
"""
        )
    with scenario_col:
        st.markdown(
            """
### 适用合同类型
- 买卖合同
- 服务合同
- 补充协议
- 保密协议
- 投融资条款
- 多附件组合文件
"""
        )
    with risk_col:
        st.markdown(
            """
### 典型风险点
- 付款条件前后冲突
- 违约责任倒挂
- 权利义务不对等
- 验收标准模糊
- 附件覆盖主合同
- 自动续约或解除陷阱
"""
        )
    st.markdown(
        """
### 这个系统怎么工作
- 第一步：上传一份或多份合同、补充协议、附件或说明文件，系统会按顺序整合解析。
- 第二步：如果开启脱敏，系统会先在本地把人名、金额、公司名等敏感信息替换后，再发送给模型。
- 第三步：三个模型并发审查，同步识别逻辑漏洞、条款陷阱、违约责任和文件之间的冲突关系。
- 第四步：系统结合用户画像、本次重点关注和本地历史记忆，生成终审汇总意见与修订建议。
- 第五步：输出风险评分、分模型审查结果、终审报告和可下载的 Word / ZIP 文件。
"""
    )

    uploaded_files = st.file_uploader(
        "上传 PDF / Word 法律文书，可一次上传多个文件",
        type=["pdf", "doc", "docx"],
        accept_multiple_files=True,
    )
    audit_button = st.button("开始并发审核", type="primary", use_container_width=True)
    clear_result_button = st.button("清空当前结果", use_container_width=True)

    if clear_result_button:
        clear_cached_audit_results()
        st.info("已清空当前缓存结果，请重新上传或重新开始审核。")

    if not uploaded_files:
        clear_cached_audit_results()
        st.info("请先上传至少一份 PDF 或 Word 文档。")
        return

    upload_signature = build_upload_signature(uploaded_files)
    cached_signature = st.session_state.get("audit_result_signature")
    if cached_signature and cached_signature != upload_signature:
        clear_cached_audit_results()

    cached_results = st.session_state.get("audit_results")
    has_cached_results = bool(cached_results) and st.session_state.get("audit_result_signature") == upload_signature

    if not audit_button and not has_cached_results:
        file_info_df = pd.DataFrame(
            [{"顺序": index + 1, "文件名": file.name} for index, file in enumerate(uploaded_files)]
        )
        st.subheader("待审文件列表")
        st.dataframe(file_info_df, use_container_width=True, hide_index=True)
        return

    if has_cached_results and not audit_button:
        render_cached_audit_results(cached_results)
        return

    try:
        parsed_documents = parse_uploaded_documents(uploaded_files)
        original_text = build_combined_document_text(parsed_documents)
        if not original_text.strip():
            st.warning("所有文档提取后内容为空或暂未成功提取文本。")
            return
    except Exception as exc:
        st.error(f"文档解析失败：{exc}")
        return

    _, mem0_init_error = init_local_mem0(settings)
    if mem0_init_error:
        mem0_status = mem0_init_error
    else:
        past_experience = search_past_experience(original_text[:500], settings)
        if past_experience and "失败" not in past_experience and "不可用" not in past_experience:
            memory_context = f"{memory_context}\n\n{past_experience}".strip()
            mem0_status = "Mem0 本地记忆已启用并完成检索。"
        else:
            mem0_status = past_experience

    file_info_df = pd.DataFrame(
        [
            {
                "顺序": document.order,
                "文件名": document.file_name,
                "字符数": len(document.text),
            }
            for document in parsed_documents
        ]
    )
    st.subheader("已解析文件")
    st.dataframe(file_info_df, use_container_width=True, hide_index=True)

    redacted_text = original_text
    placeholder_map: dict[str, str] = {}
    if enable_desensitization:
        redacted_text, placeholder_map = desensitize_text(original_text)

    with st.spinner(f"正在并发调用 {MODEL_LABELS['gpt']}、{MODEL_LABELS['claude']}、{MODEL_LABELS['gemini']}..."):
        raw_outputs = execute_async_review(
            configs,
            redacted_text,
            profile_text,
            f"{memory_context}\n\n本次重点关注：{focus_anchor or '暂无'}",
        )

    restored_outputs = {
        name: restore_text(text, placeholder_map) if enable_desensitization else text
        for name, text in raw_outputs.items()
    }

    summary_error = None
    revision_error = None
    summary_output = ""
    revision_output = ""

    stage_notice = st.empty()
    summary_config = with_timeout_cap(configs["summary"], SUMMARY_TIMEOUT_CAP)
    revision_config = with_timeout_cap(configs["summary"], REVISION_TIMEOUT_CAP)

    try:
        stage_notice.info(f"正在生成终审汇总，最长等待约 {summary_config.timeout} 秒...")
        with st.spinner("正在生成终审汇总..."):
            redacted_summary = summarize_reviews(
                summary_config,
                redacted_text,
                profile_text,
                raw_outputs,
                f"{memory_context}\n\n本次重点关注：{focus_anchor or '暂无'}",
            )
        summary_output = restore_text(redacted_summary, placeholder_map) if enable_desensitization else redacted_summary
    except Exception as exc:
        summary_error = str(exc)

    try:
        if summary_output:
            stage_notice.info(f"正在生成修订版草稿，最长等待约 {revision_config.timeout} 秒...")
            with st.spinner("正在生成修订版草稿..."):
                redacted_revision = generate_revision_draft(
                    revision_config,
                    redacted_text,
                    profile_text,
                    summary_output if not enable_desensitization else restore_text(redacted_summary, placeholder_map),
                    f"{memory_context}\n\n本次重点关注：{focus_anchor or '暂无'}",
                )
            revision_output = restore_text(redacted_revision, placeholder_map) if enable_desensitization else redacted_revision
    except Exception as exc:
        revision_error = str(exc)
    finally:
        if summary_output and revision_output:
            stage_notice.success("终审汇总与修订版草稿已生成完成。")
        elif summary_output:
            stage_notice.warning("终审汇总已完成，修订版草稿未成功生成或已超时。")
        elif summary_error:
            stage_notice.error("终审汇总未完成，请检查接口状态或稍后重试。")
        else:
            stage_notice.empty()

    score_rows = []
    for model_name, output in restored_outputs.items():
        score_rows.append(
            {
                "模型": model_name,
                "风险评分": extract_risk_score(output),
                "状态": "成功" if "调用失败" not in output and "未配置完整" not in output else "异常",
            }
        )

    if summary_output:
        score_rows.append(
            {
                "模型": "终审汇总",
                "风险评分": extract_risk_score(summary_output),
                "状态": "成功",
            }
        )

    score_df = pd.DataFrame(score_rows)
    st.subheader("合规性打分")
    st.dataframe(score_df, use_container_width=True, hide_index=True)

    col1, col2, col3 = st.columns(3)
    with col1:
        st.subheader(MODEL_LABELS["gpt"])
        st.markdown(restored_outputs.get(MODEL_LABELS["gpt"], "暂无结果"))
    with col2:
        st.subheader(MODEL_LABELS["claude"])
        st.markdown(restored_outputs.get(MODEL_LABELS["claude"], "暂无结果"))
    with col3:
        st.subheader(MODEL_LABELS["gemini"])
        st.markdown(restored_outputs.get(MODEL_LABELS["gemini"], "暂无结果"))

    st.subheader("终审汇总报告")
    if summary_error:
        st.error(f"终审汇总失败：{summary_error}")
    else:
        st.markdown(summary_output or "暂无终审结果")

    st.subheader("修订版导出")
    if revision_error:
        st.error(f"修订版生成失败：{revision_error}")
    elif revision_output:
        st.markdown(revision_output)

    st.subheader("结果下载")
    export_error = None
    export_files: list[tuple[str, bytes]] = []
    zip_bytes = b""
    saved_output_dir = ""
    saved_file_paths: list[str] = []
    batch_name = "__".join(document.file_name for document in parsed_documents[:3])
    if len(parsed_documents) > 3:
        batch_name = f"{batch_name}__等{len(parsed_documents)}份文件"
    safe_basename = sanitize_file_basename(batch_name)

    try:
        for model_name, content in restored_outputs.items():
            export_files.append(
                (
                    f"{safe_basename}_{model_name}.docx",
                    build_analysis_docx("、".join(document.file_name for document in parsed_documents), model_name, content),
                )
            )
        if summary_output:
            export_files.append(
                (
                    f"{safe_basename}_终审汇总.docx",
                    build_analysis_docx("、".join(document.file_name for document in parsed_documents), "终审汇总", summary_output),
                )
            )
        if revision_output:
            export_files.append(
                (
                    f"{safe_basename}_修订版.docx",
                    build_revision_docx(
                        "、".join(document.file_name for document in parsed_documents),
                        original_text,
                        summary_output,
                        revision_output,
                    ),
                )
            )
    except Exception as exc:
        export_error = str(exc)

    if export_error:
        st.error(f"导出失败：{export_error}")
    elif export_files:
        for file_name, file_bytes in export_files:
            st.download_button(
                label=f"下载 {file_name}",
                data=file_bytes,
                file_name=file_name,
                mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                use_container_width=True,
            )
        zip_bytes = build_results_zip(export_files)
        st.download_button(
            "下载全部结果 ZIP",
            data=zip_bytes,
            file_name=f"{safe_basename}_全部审查结果.zip",
            mime="application/zip",
            use_container_width=True,
        )

    if export_files and not export_error:
        try:
            saved_output_dir, saved_file_paths = auto_save_results_to_disk(
                safe_basename=safe_basename,
                export_files=export_files,
                zip_bytes=zip_bytes,
                zip_file_name=f"{safe_basename}_全部审查结果.zip",
            )
            st.success(f"本次结果已自动落盘到：`{saved_output_dir}`")
            with st.expander("查看自动落盘文件列表"):
                for file_path in saved_file_paths:
                    st.code(file_path)
        except Exception as exc:
            st.warning(f"自动落盘失败：{exc}")

    stage_message: dict[str, str] = {}
    if summary_output and revision_output:
        stage_message = {"level": "success", "text": "终审汇总与修订版草稿已生成完成。"}
    elif summary_output:
        stage_message = {"level": "warning", "text": "终审汇总已完成，修订版草稿未成功生成或已超时。"}
    elif summary_error:
        stage_message = {"level": "error", "text": "终审汇总未完成，请检查接口状态或稍后重试。"}

    st.session_state["audit_result_signature"] = upload_signature
    st.session_state["audit_results"] = {
        "file_info_rows": file_info_df.to_dict("records"),
        "score_rows": score_df.to_dict("records"),
        "restored_outputs": restored_outputs,
        "summary_error": summary_error,
        "revision_error": revision_error,
        "summary_output": summary_output,
        "revision_output": revision_output,
        "export_error": export_error,
        "export_files": export_files,
        "zip_bytes": zip_bytes,
        "zip_file_name": f"{safe_basename}_全部审查结果.zip" if export_files and not export_error else "",
        "original_text": original_text,
        "stage_message": stage_message,
        "saved_output_dir": saved_output_dir,
        "saved_file_paths": saved_file_paths,
    }

    save_memory_entry(
        profile_summary=profile_text[:300],
        preferences={
            "file_names": [document.file_name for document in parsed_documents],
            "desensitization": enable_desensitization,
            "summary_model": settings["SUMMARY_MODEL"],
            "focus_points": focus_anchor[:500],
            "summary_excerpt": summary_output[:1000],
        },
    )

    risk_score_value = extract_risk_score(summary_output) if summary_output else None
    store_contract_insights(
        summary_output,
        {
            "file_name": "、".join(document.file_name for document in parsed_documents),
            "file_names": [document.file_name for document in parsed_documents],
            "focus_points": focus_anchor[:500],
            "risk_score": risk_score_value if risk_score_value is not None else "",
        },
        settings,
    )

    with st.expander("查看提取后的原始文本"):
        st.text_area("文书文本", original_text, height=360)


if __name__ == "__main__":
    main()
