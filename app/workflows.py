"""后台任务的业务流程，不访问任何界面控件。"""
from contextlib import aclosing
import logging
import struct
from app.models import EMBEDDING_TEXT_VERSION, EmbeddingResult
from app.retrieval.embedding_service import embedding_cache_key, embedding_input_hash, pack_vector, unpack_vector

from app.qa.chat_service import build_evidence_context, shrink_conversation_context
from app.qa.assessment_service import EvidenceAssessmentService, is_context_overflow
from app.qa.evidence_service import calculate_reliability, fallback_query_plan, make_excerpt, serializable_plan
from app.retrieval.retrieval_service import RetrievalService
from app.projects.project_service import ProjectService

logger = logging.getLogger(__name__)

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
                 chat=None, chat_config=None, mode="standard"):
    result = await RetrievalService(repository, vectors, embedding).retrieve(
        version_id, question, mode, config, token=token)
    rows, vector_scores = result["rows"], result["scores"]
    analyses, ai_available, fallback_reason, assessment_stats = {}, False, "", {}
    if rows and chat and chat_config and all(chat_config.get(key) for key in ("api_key", "base_url", "model")):
        assessor = EvidenceAssessmentService(chat, repository if hasattr(repository, "get_runtime_profile") else None,
                                             version_id=version_id, source="search")
        try:
            analyses, assessment_stats = await assessor.assess_batches(
                question, fallback_query_plan(question), rows, chat_config, token)
            ai_available = bool(analyses)
        except Exception as exc:
            logger.warning("search assessment unavailable: %s", type(exc).__name__)
    if not ai_available:
        fallback_reason = "证据评估不可用，仅显示向量相关性"
    return {"question": question, "rows": rows, "scores": vector_scores,
            "confidence_scores": {key: item["evidence_score"] for key, item in analyses.items()},
            "ast_candidate_count": len(rows), "analyses": analyses,
            "ai_available": ai_available, "score_mode": "full" if ai_available else "vector_fallback",
            "assessment_stats": assessment_stats,
            "ai_fallback_reason": fallback_reason, "retrieval_stats": result["stats"],
            "sources": result["sources"]}



async def answer(embedding, vectors, repository, chat, version_id, question, embedding_config,
                 chat_config, token, emit, mode="standard", conversation_context=""):
    if hasattr(chat, "reset_request_metrics"):
        chat.reset_request_metrics()
    contextual_question = (f"{conversation_context}\n\n本轮追问：{question}"
                           if conversation_context else question)
    assessor = EvidenceAssessmentService(chat, repository if hasattr(repository, "get_runtime_profile") else None,
                                         version_id=version_id, source="answer")
    emit("stage", "分析问题")
    try:
        plan = await assessor.plan(contextual_question, chat_config)
    except Exception as exc:
        logger.warning("question planning unavailable: %s", type(exc).__name__)
        plan = fallback_query_plan(contextual_question)
    token.check()
    emit("stage", "检索代码")
    result = await RetrievalService(repository, vectors, embedding).retrieve(
        version_id, contextual_question, mode, embedding_config, plan, token)
    rows, scores = result["rows"], result["scores"]
    analyses, assessment_stats, ai_available = {}, {}, False
    fallback_reason = ""
    try:
        analyses, assessment_stats = await assessor.assess_batches(
            contextual_question, plan, rows, chat_config, token, emit) if rows else ({}, {})
        if rows and not analyses:
            raise ValueError("AI 未返回有效证据评估")
        ai_available = bool(analyses)
    except Exception as exc:
        logger.warning("multidimensional assessment unavailable: %s", type(exc).__name__)
        fallback_reason = f"证据评估不可用（{type(exc).__name__}），按向量相关性排序"
    token.check()
    if ai_available and any(item.get("display") and item.get("evidence_role") != "irrelevant"
                            for item in analyses.values()):
        emit("stage", "统一校准")
        try:
            analyses = await assessor.calibrate(plan, rows, analyses, chat_config)
        except Exception as exc:
            logger.warning("证据校准未完成，沿用多维评分排序（%s）", type(exc).__name__)
            assessment_stats["calibration_fallback"] = True
    selected = _select_evidence(rows, analyses, scores, plan, mode, ai_available)
    # 无证据是正常的对话场景；仍调用 Chat，但不附加无关代码和虚构引用。
    no_code_evidence = not selected
    context_rows = []
    per_chunk_budget = max(400, min(2400, 14000 // max(1, len(selected))))
    for row in selected:
        value = dict(row)
        excerpt = make_excerpt(row, question, per_chunk_budget)
        value["content"] = excerpt.content
        context_rows.append(value)
        if row["chunk_id"] in analyses:
            analyses[row["chunk_id"]]["truncated"] = excerpt.truncated
    context, evidence = build_evidence_context(context_rows, scores, limit=len(context_rows),
                                               analyses=analyses if ai_available else None)
    if no_code_evidence:
        context = ("[NO_CODE_EVIDENCE]\n当前未选出与问题相关的代码证据。"
                   "日常交流请自然回应；如果用户询问当前项目的具体实现，"
                   "请说明源码依据不足，并提示需要补充的文件或问题信息。不要编造项目事实或引用编号。")
    for item in evidence:
        detail = analyses.get(item["chunk_id"], {})
        item.update({"evidence_role": detail.get("evidence_role"),
                     "supports_aspects": detail.get("supports_aspects", []),
                     "truncated": detail.get("truncated", False),
                     **{key: detail.get(key) for key in ("relevance", "direct_support",
                         "completeness", "structural_consistency")}})
    emit("stage", "生成回答")
    parts = []
    active_history = conversation_context
    async def stream_context(value):
        arguments = (question, value, chat_config["api_key"],
                     chat_config["base_url"], chat_config["model"])
        stream_call = (chat.astream_answer(*arguments, active_history)
                       if active_history else chat.astream_answer(*arguments))
        async with aclosing(stream_call) as stream:
            async for text in stream:
                token.check()
                parts.append(text)
                emit("text", text)
    try:
        await stream_context(context)
    except Exception as exc:
        if parts or no_code_evidence or not is_context_overflow(exc):
            raise
        # 只有尚未输出任何字符时才缩减并重试，避免回答重复拼接。
        selected = selected[:max(1, len(selected) // 2)]
        shortened = []
        for row in selected:
            value = dict(row)
            value["content"] = make_excerpt(row, question, max(400, per_chunk_budget // 2)).content
            shortened.append(value)
        context, evidence = build_evidence_context(shortened, scores,
                                                    limit=len(selected), analyses=analyses if ai_available else None)
        try:
            await stream_context(context)
        except Exception as retry_exc:
            if parts or not active_history or not is_context_overflow(retry_exc):
                raise
            active_history = shrink_conversation_context(active_history)
            await stream_context(context)
    token.check()
    answer_text = "".join(parts)
    reliability = None
    score_mode = "no_code_evidence" if no_code_evidence else "vector_fallback" if not ai_available else "unverified"
    if ai_available and evidence:
        emit("stage", "核验覆盖度")
        try:
            verification = await assessor.verify_answer(contextual_question, answer_text, plan, evidence, chat_config)
            reliability = calculate_reliability(plan,
                [analyses[item["chunk_id"]] for item in evidence if item["chunk_id"] in analyses], verification)
            score_mode = "full"
        except Exception as exc:
            logger.warning("answer verification unavailable: %s", type(exc).__name__)
    average = (sum(item.get("final_score", item["score"]) for item in evidence) / len(evidence)
               if evidence else None)
    chat_metrics = chat.request_metrics() if hasattr(chat, "request_metrics") else None
    return {"question": question, "answer": answer_text, "rows": rows, "scores": scores,
            "confidence_scores": {key: value["evidence_score"] for key, value in analyses.items()}
                                 if ai_available else scores,
            "evidence": evidence, "average_score": average, "ai_available": ai_available,
            "ai_selected_count": len(selected), "displayed_count": len(evidence),
            "analyses": analyses, "ai_fallback_reason": fallback_reason,
            "evidence_mode": "low_relevance" if no_code_evidence else "normal" if ai_available else "ai_unavailable",
            "score_mode": score_mode, "query_plan": serializable_plan(plan),
            "retrieval_stats": {**result["stats"], "final_evidence": len(evidence)},
            "assessment_stats": assessment_stats, "reliability": reliability,
            "version_id": version_id, "mode": mode, "chat_metrics": chat_metrics}


def _select_evidence(rows, analyses, scores, plan, mode, ai_available):
    cap = 16 if mode == "deep" else 6
    if not ai_available:
        return rows[:cap]
    candidates = [row for row in rows if analyses.get(row["chunk_id"], {}).get("display")
                  and analyses[row["chunk_id"]].get("evidence_role") != "irrelevant"]
    candidates.sort(key=lambda row: (analyses[row["chunk_id"]].get("calibrated_rank", 999),
                                     -analyses[row["chunk_id"]]["evidence_score"]))
    selected, covered = [], set()
    for aspect in plan.aspects:
        matching = [row for row in candidates if aspect.aspect_id in analyses[row["chunk_id"]]["supports_aspects"]]
        if matching and matching[0]["chunk_id"] not in covered:
            selected.append(matching[0]); covered.add(matching[0]["chunk_id"])
    for row in candidates:
        if len(selected) >= cap:
            break
        if row["chunk_id"] not in covered:
            selected.append(row); covered.add(row["chunk_id"])
    return selected[:cap]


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
            return f"Chat API 连接成功，模型 {config['model']} 可用。系统会自动分批处理代码证据。"
        dimensions = int(config["dimensions"])
        response = await client.embeddings.create(model=config["model"], input=["连接测试"], dimensions=dimensions, encoding_format="float")
        actual = len(response.data[0].embedding)
        if actual != dimensions:
            raise ValueError(f"接口返回维度 {actual}，与配置的 {dimensions} 不一致")
        return f"连接成功，返回维度 {actual}"
