from __future__ import annotations

# Preços aproximados da API Anthropic em USD por milhão de tokens.
# Ajuste esta tabela para refletir o contrato/tabela vigente da sua conta.
MODEL_PRICING: dict[str, dict[str, float]] = {
    "claude-opus": {"input": 15.0, "output": 75.0},
    "claude-sonnet": {"input": 3.0, "output": 15.0},
    "claude-haiku": {"input": 0.8, "output": 4.0},
}
DEFAULT_PRICING = {"input": 3.0, "output": 15.0}


def _lookup(model: str) -> dict[str, float]:
    lowered = model.lower()
    for key, prices in MODEL_PRICING.items():
        if key in lowered:
            return prices
    return DEFAULT_PRICING


def estimate_cost_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    prices = _lookup(model)
    cost = (input_tokens / 1_000_000) * prices["input"] + (output_tokens / 1_000_000) * prices["output"]
    return round(cost, 6)
