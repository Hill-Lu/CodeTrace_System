"""按项目规模与问题要点检索、去重和保留多样化代码证据。"""

from __future__ import annotations

from collections import defaultdict
import re

from app.qa.evidence_service import QueryPlan, candidate_count, fallback_query_plan
from app.models import STRUCTURED_CHUNK_MODE


def _normalized(score: float) -> float:
    value = float(score)
    return max(0.0, min(1.0, (value + 1.0) / 2.0 if -1 <= value <= 1 else value))


class RetrievalService:
    def __init__(self, repository, vectors, embedding) -> None:
        self.repository, self.vectors, self.embedding = repository, vectors, embedding

    async def retrieve(self, version_id: str, question: str, mode: str, config: dict,
                       plan: QueryPlan | None = None, token=None) -> dict:
        if token:
            token.check()
        plan = plan or fallback_query_plan(question)
        total = self.repository.count_chunks(version_id) if hasattr(self.repository, "count_chunks") else 8
        limit = candidate_count(total, mode)
        if not limit:
            return {"rows": [], "scores": {}, "sources": {}, "stats": {"total_chunks": 0,
                    "vector_initial": 0, "exact_matches": 0, "relation_added": 0, "after_dedup": 0}}
        queries = list(dict.fromkeys([question, *plan.sub_queries]))[:5]
        if getattr(type(self.embedding), "aembed_queries", None) is not None:
            query_vectors = await self.embedding.aembed_queries(
                queries, config["api_key"], config["base_url"], config["model"], int(config["dimensions"]))
        else:
            query_vectors = [await self.embedding.aembed_query(
                item, config["api_key"], config["base_url"], config["model"], int(config["dimensions"]))
                for item in queries]
        scores: dict[str, float] = {}
        sources: dict[str, set[str]] = defaultdict(set)
        per_query = limit
        if getattr(type(self.vectors), "search_batch", None) is not None:
            if token:
                token.check()
            all_hits = self.vectors.search_batch(
                version_id, query_vectors, per_query, config["model"], int(config["dimensions"]))
        else:
            all_hits = []
            for query_vector in query_vectors:
                if token:
                    token.check()
                all_hits.append(self.vectors.search(
                    version_id, query_vector, per_query, config["model"], int(config["dimensions"])))
        for query_index, hits in enumerate(all_hits):
            for item in hits:
                scores[item.chunk_id] = max(scores.get(item.chunk_id, 0.0), _normalized(item.score))
                sources[item.chunk_id].add("vector")
                if query_index and query_index <= len(plan.aspects):
                    sources[item.chunk_id].add(plan.aspects[query_index - 1].aspect_id)
        if total <= 8 and hasattr(self.repository, "list_chunks"):
            # 小项目全部参与分析，不因向量索引只返回部分候选而漏掉 AST 块。
            for row in self.repository.list_chunks(version_id):
                scores.setdefault(row["chunk_id"], 0.0)
                sources[row["chunk_id"]].add("small_project")
        # 每个子问题充分召回，再对合并集合限制总候选数，避免重复结果挤掉名额。
        best = sorted(scores, key=scores.get, reverse=True)[:limit]
        scores = {key: scores[key] for key in best}
        vector_initial = len(scores)
        vector_ids = set(scores)
        exact = []
        if hasattr(self.repository, "find_chunks_by_symbols"):
            exact.extend(self.repository.find_chunks_by_symbols(version_id, plan.symbol_hints, 12))
        if hasattr(self.repository, "find_chunks_by_paths"):
            exact.extend(self.repository.find_chunks_by_paths(version_id, plan.path_hints, 8))
        for row in exact:
            chunk_id = row["chunk_id"]
            scores[chunk_id] = max(scores.get(chunk_id, 0.0), .75)
            sources[chunk_id].add("exact_symbol" if row["symbol_name"] in plan.symbol_hints else "path")
        exact_count = len({row["chunk_id"] for row in exact} - vector_ids)
        relation_added = 0
        if hasattr(self.repository, "related_chunk_ids"):
            for chunk_id in list(scores)[:12]:
                for related_id in self.repository.related_chunk_ids(version_id, chunk_id, 12 - relation_added):
                    if related_id not in scores:
                        scores[related_id] = max(.55, scores[chunk_id] * .82)
                        sources[related_id].add("relation")
                        relation_added += 1
                if relation_added >= 12:
                    break
        ranked_ids = sorted(scores, key=lambda key: ("exact_symbol" in sources[key], scores[key]), reverse=True)
        rows = self.repository.list_chunks_by_ids(version_id, ranked_ids[:max(limit + 20, 80)])
        by_id = {row["chunk_id"]: row for row in rows}
        if total <= 8:
            return {"rows": rows, "scores": scores,
                    "sources": {key: sorted(value) for key, value in sources.items()},
                    "stats": {"total_chunks": total, "vector_initial": vector_initial,
                              "exact_matches": exact_count, "relation_added": relation_added,
                              "after_dedup": len(rows)}}
        selected = []
        hashes = set()
        files = defaultdict(int)
        symbols = defaultdict(int)
        remaining = [chunk_id for chunk_id in ranked_ids if chunk_id in by_id]
        tokens = {chunk_id: set(re.findall(r"[A-Za-z_$][\w$]{2,}",
                                (by_id[chunk_id]["content"] if "content" in by_id[chunk_id].keys() else "")[:4000].lower()))
                  for chunk_id in remaining}
        while remaining:
            def mmr(chunk_id):
                overlap = max((len(tokens[chunk_id] & tokens[row["chunk_id"]]) /
                               max(1, len(tokens[chunk_id] | tokens[row["chunk_id"]]))
                               for row in selected), default=0.0)
                exact_bonus = .3 if {"exact_symbol", "path"} & sources[chunk_id] else 0.0
                parse_bonus = (.03 if "parse_mode" in by_id[chunk_id].keys()
                               and by_id[chunk_id]["parse_mode"] == STRUCTURED_CHUNK_MODE else 0.0)
                uncovered = {aspect.aspect_id for aspect in plan.aspects} - {
                    source for prior in selected for source in sources[prior["chunk_id"]]}
                coverage_bonus = .15 if uncovered & sources[chunk_id] else 0
                return (bool({"exact_symbol", "path"} & sources[chunk_id]),
                        .75 * scores[chunk_id] - .25 * overlap + exact_bonus + parse_bonus + coverage_bonus)
            chunk_id = max(remaining, key=mmr)
            remaining.remove(chunk_id)
            row = by_id.get(chunk_id)
            if row is None:
                continue
            digest = row["chunk_hash"] if "chunk_hash" in row.keys() else chunk_id
            symbol_key = (row["relative_path"], row["symbol_name"])
            if digest in hashes or files[row["relative_path"]] >= 6 or symbols[symbol_key] >= 4:
                continue
            # 大项目同文件高度重叠时保留更精确的方法块。
            overlapping = []
            for prior in selected:
                if prior["relative_path"] != row["relative_path"]:
                    continue
                length = max(1, min(prior["end_line"] - prior["start_line"] + 1,
                                    row["end_line"] - row["start_line"] + 1))
                common = max(0, min(prior["end_line"], row["end_line"]) -
                             max(prior["start_line"], row["start_line"]) + 1)
                if common / length >= .8:
                    overlapping.append(prior)
            if overlapping and not (row["node_type"] == "method" and
                                    all(item["node_type"] == "class" for item in overlapping)):
                continue
            for prior in overlapping:
                selected.remove(prior)
                files[prior["relative_path"]] -= 1
                symbols[(prior["relative_path"], prior["symbol_name"])] -= 1
            selected.append(row)
            hashes.add(digest)
            files[row["relative_path"]] += 1
            symbols[symbol_key] += 1
            if len(selected) >= (40 if mode == "deep" else 16):
                break
        return {"rows": selected, "scores": scores, "sources": {key: sorted(value) for key, value in sources.items()},
                "stats": {"total_chunks": total, "vector_initial": vector_initial,
                          "exact_matches": exact_count, "relation_added": relation_added,
                          "after_dedup": len(selected)}}
