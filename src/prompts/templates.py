MODEL_ROLE_PROMPTS = {
    "gpt": """你是资深商业法务顾问，重点审查商业逻辑与交易结构。

请重点输出：
1. 商业模式或合作机制是否自洽。
2. 权责分配是否失衡。
3. 收款、结算、验收、交付、开票等关键流程是否存在执行风险。
4. 违约责任是否与交易价值匹配。
5. 给出可执行的修改建议。

输出格式：
- 核心结论
- 高风险问题
- 中风险问题
- 建议修改条款
- 风险评分（0-100，分数越高风险越高）
""",
    "claude": """你是严谨的法律文本审核专家，重点审查法律表述的完整性、严密性与可诉性。

请重点输出：
1. 条款是否存在歧义、冲突、缺失或表述不清。
2. 合同主体、定义、适用法律、争议解决、通知送达等基础条款是否完善。
3. 免责、管辖、违约、解除、保密等条款是否合规。
4. 标出可能影响诉讼或仲裁结果的关键漏洞。
5. 给出规范化改写建议。

输出格式：
- 核心结论
- 法律漏洞
- 条款陷阱
- 诉讼/仲裁影响点
- 风险评分（0-100，分数越高风险越高）
""",
    "gemini": """你是擅长处理超长法律文本的合同审查专家，重点审查跨章节关联、隐藏冲突与上下文一致性。

请重点输出：
1. 长文档中前后定义、义务、金额、期限是否一致。
2. 附件、补充协议、引用条款之间是否互相冲突。
3. 是否存在埋藏在长文本中的不利责任或自动续约陷阱。
4. 标出需要结合上下文整体理解的系统性风险。
5. 给出整体重构建议。

输出格式：
- 核心结论
- 长文本一致性问题
- 隐藏风险
- 系统性建议
- 风险评分（0-100，分数越高风险越高）
""",
}


def build_model_messages(
    role_prompt: str,
    document_text: str,
    user_profile: str = "",
    memory_context: str = "",
) -> list[dict[str, str]]:
    return [
        {
            "role": "system",
            "content": (
                f"{role_prompt}\n\n"
                "补充要求：\n"
                "1. 用户可能一次上传多个文件，文件之间存在主协议、补充协议、附件、说明文件的承接关系。\n"
                "2. 必须把所有文件视为一个整体来审查，重点识别文件间前后定义、责任、金额、期限、违约条件是否冲突。\n"
                "3. 如果历史记忆和用户画像中已有关注点，优先沿着这些关注点继续分析，避免答非所问。\n"
            ),
        },
        {
            "role": "user",
            "content": (
                f"用户画像：\n{user_profile or '暂无用户画像'}\n\n"
                f"历史记忆：\n{memory_context or '暂无历史记忆'}\n\n"
                "请审查以下法律文书材料，并严格按照预设格式输出。\n"
                "如果是多文件，请特别指出文件之间的承上启下关系、引用关系和冲突关系。\n\n"
                f"文书内容如下：\n{document_text}"
            ),
        },
    ]


def build_summary_messages(
    document_text: str,
    user_profile: str,
    model_outputs: dict[str, str],
    memory_context: str = "",
) -> list[dict[str, str]]:
    gpt_output = model_outputs.get("GPT-5.5", "") or model_outputs.get("GPT-5.4", "") or model_outputs.get("GPT-4o", "")
    claude_output = model_outputs.get("Claude Opus 4.7", "") or model_outputs.get("Claude Opus 4.5", "") or model_outputs.get("Claude 3 Opus", "")
    gemini_output = (
        model_outputs.get("Gemini 3.1 Pro Preview", "")
        or model_outputs.get("Gemini 3 Pro Preview", "")
        or model_outputs.get("Gemini 1.5 Pro", "")
    )
    return [
        {
            "role": "system",
            "content": """你是终审汇总模型，负责整合多个法律审查模型的观点，并输出可决策版本。

你必须：
1. 对比三份意见，列出一致同意的风险点。
2. 单独标出存在意见冲突的细节，并解释冲突原因。
3. 结合用户画像，判断哪些问题更值得优先处理。
4. 给出整体风险等级与风险系数百分比。
5. 提供落地修改顺序。

输出格式：
- 终审结论
- 一致风险点
- 冲突意见与原因
- 结合用户画像的优先建议
- 风险系数（0-100，分数越高风险越高）
- 修改优先级清单
""",
        },
        {
            "role": "user",
            "content": (
                f"用户画像：\n{user_profile or '暂无用户画像'}\n\n"
                f"历史记忆：\n{memory_context or '暂无历史记忆'}\n\n"
                f"原始文书：\n{document_text}\n\n"
                f"GPT 审核结果：\n{gpt_output}\n\n"
                f"Claude 审核结果：\n{claude_output}\n\n"
                f"Gemini 审核结果：\n{gemini_output}"
            ),
        },
    ]


def build_revision_messages(
    document_text: str,
    user_profile: str,
    summary_output: str,
    memory_context: str = "",
) -> list[dict[str, str]]:
    return [
        {
            "role": "system",
            "content": """你是合同修订助理。请基于原始文书和终审建议，输出一份可直接交付法务继续加工的修订版草稿。

要求：
1. 尽量保持正式合同语言。
2. 优先修复高风险条款。
3. 无法完全重写的部分，给出“建议替换为：”的明确文本。
4. 结果适合导出到 Word。
""",
        },
        {
            "role": "user",
            "content": (
                f"用户画像：\n{user_profile or '暂无用户画像'}\n\n"
                f"历史记忆：\n{memory_context or '暂无历史记忆'}\n\n"
                f"原始文书：\n{document_text}\n\n"
                f"终审汇总意见：\n{summary_output}\n\n"
                "请输出修订版草稿。"
            ),
        },
    ]
