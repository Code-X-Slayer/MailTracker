from __future__ import annotations

from typing import Any

from fastembed import TextEmbedding
from pymongo import MongoClient, UpdateOne
from pymongo.collection import Collection

MODEL_NAME = "sentence-transformers/all-MiniLM-L6-v2"
DATABASE_NAME = "mailtracker"
COLLECTION_NAME = "email_vectors"
VECTOR_INDEX_NAME = "email_vector_index"


def create_embedder() -> TextEmbedding:
    return TextEmbedding(model_name=MODEL_NAME)


def create_vector_collection(uri: str) -> tuple[MongoClient, Collection]:
    client = MongoClient(uri, serverSelectionTimeoutMS=5000)
    return client, client[DATABASE_NAME][COLLECTION_NAME]


def store_email_vectors(
    collection: Collection,
    embedder: TextEmbedding,
    email_records: list[dict[str, Any]],
) -> int:
    if not email_records:
        return 0

    message_ids = [str(record["gmail_message_id"]) for record in email_records]
    existing_ids = {
        record["_id"]
        for record in collection.find(
            {"_id": {"$in": message_ids}},
            {"_id": 1},
        )
    }
    new_records = [
        record
        for record, message_id in zip(email_records, message_ids, strict=True)
        if message_id not in existing_ids
    ]
    if not new_records:
        return 0

    embeddings = embedder.embed(
        [str(record["searchable_text"]) for record in new_records],
        batch_size=32,
    )
    operations = []
    for record, embedding in zip(new_records, embeddings, strict=True):
        message_id = str(record["gmail_message_id"])
        document = {
            **record,
            "_id": message_id,
            "gmail_message_id": message_id,
            "embedding": embedding.tolist(),
        }
        operations.append(
            UpdateOne(
                {"_id": message_id},
                {"$setOnInsert": document},
                upsert=True,
            )
        )

    result = collection.bulk_write(operations, ordered=False)
    return result.upserted_count


def search_emails(
    collection: Collection,
    embedder: TextEmbedding,
    question: str,
    limit: int = 5,
) -> list[dict[str, Any]]:
    if limit < 1:
        raise ValueError("limit must be at least 1")

    query_vector = next(iter(embedder.query_embed(question))).tolist()
    return list(
        collection.aggregate(
            [
                {
                    "$vectorSearch": {
                        "index": VECTOR_INDEX_NAME,
                        "path": "embedding",
                        "queryVector": query_vector,
                        "numCandidates": max(100, limit * 20),
                        "limit": limit,
                    }
                },
                {
                    "$project": {
                        "_id": 1,
                        "gmail_message_id": 1,
                        "subject": 1,
                        "sender_name": 1,
                        "sender_email": 1,
                        "received_at": 1,
                        "summary": 1,
                        "category": 1,
                        "important_details": 1,
                        "organization": 1,
                        "important_dates": 1,
                        "score": {"$meta": "vectorSearchScore"},
                    }
                },
            ]
        )
    )
