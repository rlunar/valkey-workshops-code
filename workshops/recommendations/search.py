"""Catalog queries on idx:movies: text, prefix, filters, vectors and hybrid search."""

from __future__ import annotations

import json
import os
import urllib.request

from common import MOVIE_PREFIX, MOVIES_INDEX, escape_tag, run, search_reply, text

LIST_FIELDS = ["title", "release_year", "genres", "vote_average", "vote_count"]
# Qwen3-Embedding embeds documents as-is and search queries with this instruction.
QUERY_INSTRUCTION = "Instruct: Given a web search query, retrieve relevant passages that answer the query\nQuery:"


def returned(fields: list[str]) -> list[str]:
    return ["RETURN", str(len(fields)), *fields]


def text_search(client, words: str, *, limit: int = 10):
    """Full-text match on title, overview and tagline, most-voted first.

    Without SORTBY, matches are ranked by BM25, which favours short documents that
    repeat the words; SORTBY vote_count puts well-known films first instead.
    """
    return search_reply(run(client, "FT.SEARCH", MOVIES_INDEX, words, *returned(LIST_FIELDS),
                            "SORTBY", "vote_count", "DESC", "LIMIT", "0", str(limit)))


def suggest(client, prefix: str, *, limit: int = 8):
    """Type-ahead: a prefix match on the title only.

    A prefix expands to at most search.max-term-expansions (200) indexed words.
    """
    return search_reply(run(client, "FT.SEARCH", MOVIES_INDEX, f"@title:{prefix}*", *returned(["title", "release_year"]),
                            "SORTBY", "vote_count", "DESC", "LIMIT", "0", str(limit)))


def filter_query(*, genre: str | None = None, language: str | None = None, min_rating: float | None = None,
                 min_votes: int | None = None, years: tuple[int, int] | None = None) -> str:
    """Build a filter expression; clauses separated by spaces must all match (AND)."""
    clauses = []
    if genre:
        clauses.append(f"@genres_tags:{{{escape_tag(genre)}}}")
    if language:
        clauses.append(f"@original_language:{{{escape_tag(language)}}}")
    if min_rating is not None:
        clauses.append(f"@vote_average:[{min_rating} +inf]")
    if min_votes is not None:
        clauses.append(f"@vote_count:[{min_votes} +inf]")
    if years:
        clauses.append(f"@release_year:[{years[0]} {years[1]}]")
    return " ".join(clauses) or "*"


def browse(client, query: str, *, sort: str = "vote_count", limit: int = 10):
    return search_reply(run(client, "FT.SEARCH", MOVIES_INDEX, query, *returned(LIST_FIELDS),
                            "SORTBY", sort, "DESC", "LIMIT", "0", str(limit)))


def movie_vector(client, tmdb_id: int) -> bytes:
    vector = client.hget(f"{MOVIE_PREFIX}{tmdb_id}", "embedding")
    if vector is None:
        raise SystemExit(f"movie:{tmdb_id} has no embedding (not loaded, or no overview)")
    return vector


def knn_clause(k: int, ef_runtime: int | None = None) -> str:
    """The KNN part of a query. EF_RUNTIME keeps more candidates while walking the HNSW graph."""
    ef = f" EF_RUNTIME {ef_runtime}" if ef_runtime else ""
    return f"[KNN {k} @embedding $vector{ef} AS distance]"


def knn(client, vector: bytes, *, k: int = 10, query: str = "*", fields: list[str] | None = None,
        ef_runtime: int | None = None):
    """Vector search: the k nearest movies to `vector`, optionally among those matching `query`.

    `query=>[KNN ...]` is a hybrid query: the filter selects candidates first and
    the vector search ranks only those. `distance` is the cosine distance (0 = same direction).
    """
    fields = fields or [*LIST_FIELDS, "distance"]
    return search_reply(run(client, "FT.SEARCH", MOVIES_INDEX, f"{query}=>{knn_clause(k, ef_runtime)}",
                            "PARAMS", "2", "vector", vector, *returned(fields),
                            "SORTBY", "distance", "ASC", "LIMIT", "0", str(k), "DIALECT", "2"))


def similar(client, tmdb_id: int, *, k: int = 10, query: str = "*", ef_runtime: int | None = None):
    """More like this: KNN from a movie's own vector, without the movie itself."""
    total, rows = knn(client, movie_vector(client, tmdb_id), k=k + 1, query=query, ef_runtime=ef_runtime)
    return total, [(key, fields) for key, fields in rows if key != f"{MOVIE_PREFIX}{tmdb_id}"][:k]


def embed_query(words: str) -> bytes:
    """Embed a search phrase with the same model as the catalog, through Ollama."""
    import numpy as np

    host = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")
    model = os.environ.get("EMBEDDING_MODEL", "qwen3-embedding:0.6b")
    body = json.dumps({"model": model, "input": f"{QUERY_INSTRUCTION}{words}"}).encode()
    request = urllib.request.Request(f"{host}/api/embed", data=body, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            vector = np.asarray(json.load(response)["embeddings"][0], dtype=np.float32)
    except OSError as error:
        raise SystemExit(f"Ollama at {host} did not answer ({error}); run: ollama pull {model}") from error
    return (vector / np.linalg.norm(vector)).tobytes()


def semantic(client, words: str, *, k: int = 10, query: str = "*"):
    return knn(client, embed_query(words), k=k, query=query)


def titles(client, keys: list[str]) -> dict[str, str]:
    batch = [client.hget(key, "title") for key in keys]
    return {key: text(title) for key, title in zip(keys, batch)}
