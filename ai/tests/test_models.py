import httpx

from ai.shared.models import MockModels, probe


def test_offline():
    models = MockModels()
    assert models.generate("上海") == "[mock] 上海"
    assert len(models.embed("上海")) == 1024
    assert models.embed("上海") == models.embed("上海")
    assert models.rerank("上海", ["广州", "上海"]) == [1, 0]


def test_budget_and_dimension():
    env = dict(
        MODEL_BASE_URL="https://example.invalid",
        EMBEDDING_MODEL="vector",
        RERANK_MODEL="ranking",
        MODEL_MAX_CALLS="1",
    )
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json={"data": [{"embedding": [1]}]}))
    results = probe(env, transport)["models"]
    assert results["generation"]["status"] == "missing_config"
    assert results["embedding"]["status"] == "invalid_response"
    assert results["rerank"]["status"] == "budget_or_input_limit"
