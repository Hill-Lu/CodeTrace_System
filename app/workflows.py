"""后台任务的业务流程，不访问任何界面控件。"""
from contextlib import aclosing
import logging
import struct
from app.models import EMBEDDING_TEXT_VERSION, EmbeddingResult
from app.embedding_service import embedding_cache_key, embedding_input_hash, pack_vector, unpack_vector

from .chat_service import build_evidence_context
from .project_service import ProjectService

logger = logging.getLogger(__name__)

AST_CANDIDATE_COUNT = 8
AI_WEIGHT = 0.7
VECTOR_WEIGHT = 0.3
DISPLAY_THRESHOLD = 0.6


def _normalized_vector_score(score: float) -> float:
    """FAISS 内积可能位于 [-1, 1]；统一转换为 [0, 1]。"""
    value = float(score)
    if -1.0 <= value <= 1.0:
        value = (value + 1.0) / 2.0
    return max(0.0, min(1.0, value))


async def _score_candidates(chat, question: str, rows: list, vector_scores: dict[str, float],
                            chat_config: dict | None) -> tuple[dict[str, dict], dict[str, float], bool, str]:
    """Score one search batch without persisting the temporary UI scores."""
    if chat is None or not chat_config or not all(chat_config.get(key, "").strip() for key in ("api_key", "base_url", "model")):
        return {}, dict(vector_scores), False, "AI 证据评分不可用（未配置 Chat API）"
    context, _ = build_evidence_context(rows, vector_scores)
    try:
        analyzed = await chat.analyze_evidence(
            question, context, [row["chunk_id"] for row in rows],
            chat_config["api_key"], chat_config["base_url"], chat_config["model"],
        )
        if not analyzed:
            raise ValueError("AI 未返回可匹配的证据评分")
        analyses = {}
        confidence = dict(vector_scores)
        for item in analyzed:
            block_id = item["block_id"]
            vector_score = vector_scores.get(block_id, 0.0)
            final_score = AI_WEIGHT * item["ai_score"] + VECTOR_WEIGHT * vector_score
            analyses[block_id] = {**item, "source_block_ids": [block_id],
                                  "vector_score": vector_score, "final_score": final_score}
            confidence[block_id] = final_score
        return analyses, confidence, True, ""
    except Exception as exc:
        logger.warning("evidence analysis unavailable; using vector ranking: %s", type(exc).__name__)
        return {}, dict(vector_scores), False, f"AI 证据评分不可用（{type(exc).__name__}）"


def import_project(service, source_type, path, token, emit):
    def progress(stage, current, total):
        token.check()
        emit("progress", (stage, current, total))
    # 每项任务独立持有回调，不覆盖其他任务的服务状态。
    service = ProjectService(service.repository, service.storage_root, progress)
    token.check()
    if source_type == "zip":
        return service.import_zip(path)
    if source_type == "rescan":
        return service.rescan(str(path))
    return service.import_directory(path)


async def search(embedding, vectors, repository, version_id, question, config, token,
                 chat=None, chat_config=None):
    token.check()
    dimensions = int(config["dimensions"])
    query = await embedding.aembed_query(question, config["api_key"], config["base_url"], config["model"], dimensions)
    token.check()
    # 候选数固定为 8，避免设置项、AST 表格和 AI 输入之间出现数量漂移。
    results = vectors.search(version_id, query, AST_CANDIDATE_COUNT, config["model"], dimensions)
    token.check()
    rows = repository.list_chunks_by_ids(version_id, [item.chunk_id for item in results])
    vector_scores = {item.chunk_id: _normalized_vector_score(item.score) for item in results}
    analyses, confidence_scores, ai_available, fallback_reason = await _score_candidates(
        chat, question, rows, vector_scores, chat_config,
    ) if rows else ({}, {}, False, "没有检索到候选代码块")
    return {"question": question, "rows": rows, "scores": vector_scores,
            "confidence_scores": confidence_scores,
            "raw_scores": {item.chunk_id: float(item.score) for item in results},
            "ast_candidate_count": AST_CANDIDATE_COUNT, "analyses": analyses,
            "ai_available": ai_available,
            "score_mode": "ai_weighted" if ai_available else "vector_fallback",
            "ai_fallback_reason": fallback_reason}


async def answer(embedding, vectors, repository, chat, version_id, question, embedding_config, chat_config, token, emit):
    payload = await search(embedding, vectors, repository, version_id, question, embedding_config, token,
                           chat, chat_config)
    if not payload["rows"]:
        raise RuntimeError("没有检索到可用于回答的代码块")
    # 第一阶段：让 AI 阅读全部 8 个候选块并给出独立评分。分析失败时保留候选，
    # 但明确标记为不可用，不能伪造 AI 可信度（兼容离线/旧版接口）。
    analyses = payload.get("analyses", {})
    ai_available = payload.get("ai_available", False)
    ai_fallback_reason = payload.get("ai_fallback_reason", "")

    if ai_available:
        selected_rows = [row for row in payload["rows"]
                         if row["chunk_id"] in analyses
                         and analyses[row["chunk_id"]]["display"]
                         and analyses[row["chunk_id"]]["final_score"] >= DISPLAY_THRESHOLD]
        selected_rows.sort(key=lambda row: analyses[row["chunk_id"]]["final_score"], reverse=True)
        if not selected_rows:
            # AI 评分过于保守时仍保留向量检索到的代码，避免回答被固定兜底话术替代。
            ai_fallback_reason = "AI 未筛选出达到阈值的代码块"
            selected_rows = []
    else:
        # AI 分析不可用时仍允许旧版/离线环境生成回答，但 UI 会标注无 AI 评分。
        selected_rows = payload["rows"]

    if ai_available and not selected_rows:
        candidate_scores = list(payload.get("confidence_scores", {}).values())
        context = ("[NO_CODE_EVIDENCE]\n本次候选代码块与用户问题的关联度较低。"
                   f"候选数量：{len(payload['rows'])}，最高综合可信度：{max(candidate_scores, default=0.0):.4f}。"
                   "请直接自然回答用户问题，不要引用代码块、不要添加证据编号或源码跳转。")
        evidence = []
    else:
        context, evidence = build_evidence_context(selected_rows, payload["scores"],
                                                    analyses=analyses if ai_available else None)
    parts = []
    async with aclosing(chat.astream_answer(question, context, chat_config["api_key"], chat_config["base_url"], chat_config["model"])) as stream:
        async for text in stream:
            token.check()
            parts.append(text)
            emit("text", text)
    token.check()
    average_score = (sum(item.get("final_score", item["score"]) for item in evidence) / len(evidence)
                     if evidence else sum(payload.get("confidence_scores", {}).values()) /
                     max(1, len(payload.get("confidence_scores", {}))))
    logger.info("evidence ranking: candidates=%d selected=%d displayed=%d ai_available=%s",
                len(payload["rows"]), len(selected_rows), len(evidence), ai_available)
    payload.update(answer="".join(parts), evidence=evidence, average_score=average_score,
                   ai_available=ai_available, ai_selected_count=len(selected_rows),
                   displayed_count=len(evidence), analyses=analyses,
                   ai_fallback_reason=ai_fallback_reason,
                   evidence_mode=("low_confidence" if ai_available and not evidence else
                                  "normal" if ai_available else "ai_unavailable"))
    return payload


async def embed(embedding, vectors, version_id, chunks, config, token, emit):
    if chunks is None:
        repository = vectors.repository
        total = repository.count_chunks(version_id)
        chunks = []
        for offset in range(0, total, 500):
            token.check()
            chunks.extend(repository.list_chunks_page(version_id, offset, 500))
    if not chunks:
        raise ValueError("当前版本没有可向量化的代码块")
    dimensions = int(config["dimensions"])
    model = config["model"]
    repository = vectors.repository
    descriptors = []
    for chunk in chunks:
        input_hash = embedding_input_hash(chunk)
        descriptors.append((chunk, input_hash, embedding_cache_key(input_hash, model, dimensions)))
    cached = repository.find_cached_embeddings([item[2] for item in descriptors])
    vector_by_key: dict[str, tuple[bytes, int]] = {}
    for _chunk, _input_hash, key in descriptors:
        row = cached.get(key)
        if row is None:
            continue
        try:
            vector = unpack_vector(row["vector_data"], row["vector_length"])
            if len(vector) == dimensions:
                vector_by_key[key] = (row["vector_data"], int(row["vector_length"]))
        except (TypeError, ValueError, struct.error):
            continue
    reused = len(vector_by_key)
    missing = []
    seen_missing = set()
    for chunk, _input_hash, key in descriptors:
        if key not in vector_by_key and key not in seen_missing:
            missing.append(chunk)
            seen_missing.add(key)
    generated = 0
    emit("progress", {"total": len(chunks), "reused": reused, "generated": 0,
                       "remaining": len(chunks) - reused})
    async for batch in embedding.aembed_batches(
        missing, config["api_key"], config["base_url"], model, dimensions, concurrency=4
    ):
        token.check()
        records = []
        by_chunk_id = {item["chunk_id"]: item for item in chunks}
        for result in batch:
            chunk = by_chunk_id[result.chunk_id]
            input_hash = embedding_input_hash(chunk)
            key = embedding_cache_key(input_hash, model, dimensions)
            vector_data = pack_vector(result.vector)
            vector_by_key[key] = (vector_data, len(result.vector))
            records.append((key, input_hash, model, dimensions, EMBEDDING_TEXT_VERSION,
                            pack_vector(result.vector), len(result.vector)))
        repository.save_embedding_cache_batch(records)
        generated += len(records)
        emit("progress", {"total": len(chunks), "reused": reused,
                           "generated": generated, "remaining": len(chunks) - reused - generated})
    token.check()
    def vector_items():
        for chunk, _input_hash, key in descriptors:
            packed = vector_by_key.get(key)
            if packed is None:
                raise RuntimeError("向量缓存不完整，请重新生成")
            vector_data, vector_length = packed
            values = vars(chunk) if hasattr(chunk, "__dataclass_fields__") else dict(chunk)
            yield values["chunk_id"], values["chunk_hash"], unpack_vector(vector_data, vector_length)

    if not hasattr(vectors, "build_index_stream"):
        results = []
        for chunk, _input_hash, key in descriptors:
            packed = vector_by_key.get(key)
            if packed is None:
                raise RuntimeError("向量缓存不完整，请重新生成")
            values = vars(chunk) if hasattr(chunk, "__dataclass_fields__") else dict(chunk)
            results.append(EmbeddingResult(values["chunk_id"], values["chunk_hash"], unpack_vector(*packed), model, dimensions))
        return vectors.build_index(version_id, results, model, dimensions, token=token)
    return vectors.build_index_stream(version_id, vector_items(), len(descriptors), model, dimensions, token=token)


async def test_connection(kind, config):
    from openai import AsyncOpenAI
    async with AsyncOpenAI(api_key=config["api_key"], base_url=config["base_url"], timeout=30.0, max_retries=0) as client:
        if kind == "chat":
            await client.chat.completions.create(model=config["model"], messages=[{"role": "user", "content": "连接测试，请回复 ok"}])
            return f"连接成功，模型 {config['model']} 可用"
        dimensions = int(config["dimensions"])
        response = await client.embeddings.create(model=config["model"], input=["连接测试"], dimensions=dimensions, encoding_format="float")
        actual = len(response.data[0].embedding)
        if actual != dimensions:
            raise ValueError(f"接口返回维度 {actual}，与配置的 {dimensions} 不一致")
        return f"连接成功，返回维度 {actual}"
