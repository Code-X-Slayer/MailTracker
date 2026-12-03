import os
import sys
from typing import Any

from dotenv import load_dotenv
from postgrest.exceptions import APIError as SupabaseAPIError
from pymongo.errors import PyMongoError
from supabase import Client, create_client

from agenticai_mailtracker.rag import (
    create_embedder,
    create_vector_collection,
    store_email_vectors,
)


def fetch_all_email_records(client: Client) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    page_size = 500
    offset = 0

    while True:
        response = (
            client.table("email_summaries")
            .select("*")
            .order("gmail_message_id")
            .range(offset, offset + page_size - 1)
            .execute()
        )
        for record in response.data:
            if not isinstance(record, dict):
                raise ValueError("Supabase returned an invalid email record")
            records.append(record)
        if len(response.data) < page_size:
            return records
        offset += page_size


def main() -> int:
    load_dotenv()
    supabase_url = os.getenv("SUPABASE_URL", "")
    supabase_key = os.getenv("SUPABASE_KEY", "")
    mongodb_uri = os.getenv("MONGODB_URI", "")
    missing = [
        name
        for name, value in {
            "SUPABASE_URL": supabase_url,
            "SUPABASE_KEY": supabase_key,
            "MONGODB_URI": mongodb_uri,
        }.items()
        if not value
    ]
    if missing:
        print(f"Missing environment variables: {', '.join(missing)}", file=sys.stderr)
        return 1

    mongo_client = None
    try:
        email_records = fetch_all_email_records(create_client(supabase_url, supabase_key))
        mongo_client, collection = create_vector_collection(mongodb_uri)
        mongo_client.admin.command("ping")
        count = store_email_vectors(collection, create_embedder(), email_records)
    except (SupabaseAPIError, PyMongoError, OSError, RuntimeError, ValueError) as exc:
        print(f"Could not backfill email embeddings: {exc}", file=sys.stderr)
        return 1
    finally:
        if mongo_client is not None:
            mongo_client.close()

    print(f"Found {len(email_records)} emails; created {count} new embeddings.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
