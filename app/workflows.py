"""后台任务的业务流程，不访问任何界面控件。"""
from contextlib import aclosing

from .chat_service import build_evidence_context
from .project_service import ProjectService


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


async def search(embedding, vectors, repository, version_id, question, config, token):
    token.check()
    dimensions = int(config["dimensions"])
    query = await embedding.aembed_query(question, config["api_key"], config["base_url"], config["model"], dimensions)
    token.check()
    results = vectors.search(version_id, query, int(config["top_k"]), config["model"], dimensions)
    token.check()
    rows = repository.list_chunks_by_ids(version_id, [item.chunk_id for item in results])
    return {"question": question, "rows": rows, "scores": {item.chunk_id: item.score for item in results}}


async def answer(embedding, vectors, repository, chat, version_id, question, embedding_config, chat_config, token, emit):
    payload = await search(embedding, vectors, repository, version_id, question, embedding_config, token)
    if not payload["rows"]:
        raise RuntimeError("没有检索到可用于回答的代码块")
    context, evidence = build_evidence_context(payload["rows"], payload["scores"])
    parts = []
    async with aclosing(chat.astream_answer(question, context, chat_config["api_key"], chat_config["base_url"], chat_config["model"])) as stream:
        async for text in stream:
            token.check()
            parts.append(text)
            emit("text", text)
    token.check()
    payload.update(answer="".join(parts), evidence=evidence,
                   average_score=sum(item["score"] for item in evidence) / len(evidence))
    return payload


async def embed(embedding, vectors, version_id, chunks, config, token, emit):
    batch_size = max(1, min(int(config["batch_size"]), 10))
    results = []
    for start in range(0, len(chunks), batch_size):
        token.check()
        results.extend(await embedding.aembed_chunks(chunks[start:start + batch_size], config["api_key"],
                       config["base_url"], config["model"], int(config["dimensions"])))
        emit("progress", (min(start + batch_size, len(chunks)), len(chunks)))
    token.check()
    return vectors.build_index(version_id, results, config["model"], int(config["dimensions"]), token=token)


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
