import argparse
import os
import sys

from dotenv import load_dotenv
from groq import GroqError
from langchain_core.messages import HumanMessage, SystemMessage
from pymongo.errors import PyMongoError

from agenticai_mailtracker.llm import create_llm
from agenticai_mailtracker.prompts import RAG_SYSTEM_PROMPT
from agenticai_mailtracker.rag import (
    create_embedder,
    create_vector_collection,
    search_emails,
)


def main() -> int:
    parser = argparse.ArgumentParser(description="Ask a question about stored emails.")
    parser.add_argument("question", help="question to answer using relevant emails")
    parser.add_argument("--limit", type=int, default=5, help="maximum emails to retrieve")
    args = parser.parse_args()
    if args.limit < 1:
        parser.error("--limit must be at least 1")

    load_dotenv()
    mongodb_uri = os.getenv("MONGODB_URI", "")
    groq_api_key = os.getenv("GROQ_API_KEY", "")
    groq_model = os.getenv("GROQ_MODEL", "")
    missing = [
        name
        for name, value in {
            "MONGODB_URI": mongodb_uri,
            "GROQ_API_KEY": groq_api_key,
            "GROQ_MODEL": groq_model,
        }.items()
        if not value
    ]
    if missing:
        print(f"Missing environment variables: {', '.join(missing)}", file=sys.stderr)
        return 1

    mongo_client = None
    try:
        mongo_client, collection = create_vector_collection(mongodb_uri)
        mongo_client.admin.command("ping")
        results = search_emails(collection, create_embedder(), args.question, args.limit)
    except (PyMongoError, OSError, RuntimeError, ValueError) as exc:
        print(f"Could not search email vectors: {exc}", file=sys.stderr)
        return 1
    finally:
        if mongo_client is not None:
            mongo_client.close()

    if not results:
        print("I couldn't find any relevant emails.")
        return 0

    context = "\n\n".join(
        f"""Email ID: {result["gmail_message_id"]}
Subject: {result.get("subject", "")}
Sender: {result.get("sender_name") or ""} <{result.get("sender_email") or ""}>
Received: {result.get("received_at", "")}
Category: {result.get("category", "")}
Organization: {result.get("organization") or ""}
Summary: {result.get("summary", "")}
Important details: {", ".join(result.get("important_details") or [])}
Important dates: {", ".join(result.get("important_dates") or [])}"""
        for result in results
    )

    try:
        answer = create_llm(groq_model, groq_api_key).invoke(
            [
                SystemMessage(content=RAG_SYSTEM_PROMPT),
                HumanMessage(content=f"Question: {args.question}\n\nEmails:\n{context}"),
            ]
        )
    except GroqError as exc:
        print(f"Could not generate an answer: {exc}", file=sys.stderr)
        return 1

    print(f"Answer:\n{answer.content}\n\nSources:")
    for result in results:
        print(
            f"- {result.get('subject', '(no subject)')} "
            f"(Gmail ID: {result['gmail_message_id']}, "
            f"score: {result.get('score', 0):.3f})"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
