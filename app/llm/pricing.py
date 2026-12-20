"""模型单价表（美元 / 百万 token）。未知模型按 0 计，界面会标注「未知模型不计费」。"""

from __future__ import annotations

# model 前缀 -> (输入单价, 输出单价)，单位：USD / 1M tokens
MODEL_PRICES: dict[str, tuple[float, float]] = {
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4o": (2.50, 10.00),
    "gpt-4.1-mini": (0.40, 1.60),
    "deepseek-chat": (0.27, 1.10),
    "deepseek-reasoner": (0.55, 2.19),
    "moonshot-v1-8k": (0.17, 0.17),
    "qwen2.5-coder": (0.0, 0.0),
}

_UNIT = 1_000_000


def estimate_cost(model: str, prompt_tokens: int, completion_tokens: int) -> float:
    """按最长前缀匹配单价，返回保留 6 位小数的美元成本。"""

    if not model:
        return 0.0
    normalized = model.lower()
    price: tuple[float, float] | None = None
    for name, candidate in MODEL_PRICES.items():
        if normalized.startswith(name):
            price = candidate
            break
    if price is None:
        return 0.0
    input_price, output_price = price
    cost = (prompt_tokens * input_price + completion_tokens * output_price) / _UNIT
    return round(cost, 6)