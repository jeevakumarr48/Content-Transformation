"""Real provider integration tests. Skipped unless API keys are present.

Run:  GEMINI_API_KEY=... GROQ_API_KEY=... OPENAI_API_KEY=... pytest backend/tests/test_live_providers.py -s
These make real, billable API calls (a few thousand tokens in total).
"""
import asyncio
import os

import pytest

from backend.engine import modes as M
from backend.engine.config import load_settings
from backend.engine.providers import ProviderRouter, clean_model_output

SAMPLE = ("# Battery storage in 2024\n\nGrid-scale battery storage capacity reached 12 GWh in 2024, up from 7 GWh in 2023. "
          "Lithium iron phosphate cells made up 80% of new installations because of their lower cost and longer cycle life. "
          "Operators used the batteries mainly for frequency regulation and evening peak shaving.")


def _live_settings(monkeypatch, provider):
    key = f"{provider.upper()}_API_KEY"
    if not os.getenv(key):
        pytest.skip(f"{key} not set")
    monkeypatch.setenv("AI_PROVIDER", provider)
    monkeypatch.setenv("AI_ENABLE_FALLBACK", "false")
    monkeypatch.setenv("APP_ENV", "development")
    return load_settings()


@pytest.mark.live
@pytest.mark.parametrize("provider", ["gemini", "groq", "openai"])
def test_live_transformation(monkeypatch, provider):
    settings = _live_settings(monkeypatch, provider)
    router = ProviderRouter(settings)
    options = M.TransformOptions(mode="simplify", tone="friendly")
    system = M.build_system_prompt(options, whole_document=True, part_of_many=False)
    result = asyncio.run(router.generate(system, M.build_chunk_user_prompt(SAMPLE, index=0, total=1), 2_000))
    text = clean_model_output(result.text)  # what the pipeline stores and shows
    print(f"\n[{provider} {result.model}] {text}\n")
    assert result.provider == provider and len(text.split()) > 20
    assert "12 GWh" in text and "80%" in text
    assert result.input_tokens and result.output_tokens
