from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone
from functools import lru_cache
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import uuid4

from groq import GroqError
from httpx import HTTPError as HttpxError
from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.tools import tool
from postgrest.exceptions import APIError as SupabaseAPIError
from pymongo import MongoClient
from pymongo.collection import Collection
from pymongo.errors import PyMongoError
from supabase import create_client

from agenticai_mailtracker.database import search_email_summaries
from agenticai_mailtracker.llm import create_llm
from agenticai_mailtracker.prompts import CHAT_SUMMARY_PROMPT, CHAT_SYSTEM_PROMPT
from agenticai_mailtracker.rag import (
    DATABASE_NAME,
    VECTOR_INDEX_NAME,
    create_embedder,
    search_emails,
)

logger = logging.getLogger(__name__)
CHAT_SESSIONS_COLLECTION = "chat_sessions"
CHAT_MESSAGES_COLLECTION = "chat_messages"
MAX_MESSAGE_LENGTH = 8_000
MAX_HISTORY_CHARS = 14_000
RECENT_MESSAGES_TO_KEEP = 8
MAX_TOOL_ROUNDS = 5


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _message_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    return json.dumps(content, ensure_ascii=False, default=str)


def get_chat_collections(
    mongodb_uri: str,
) -> tuple[MongoClient, Collection, Collection]:
    client = MongoClient(mongodb_uri, serverSelectionTimeoutMS=5000)
    database = client[DATABASE_NAME]
    sessions = database[CHAT_SESSIONS_COLLECTION]
    messages = database[CHAT_MESSAGES_COLLECTION]
    sessions.create_index("updated_at")
    messages.create_index([("session_id", 1), ("sequence", 1)], unique=True)
    return client, sessions, messages


def create_chat_session(sessions: Collection) -> dict[str, Any]:
    now = _utc_now()
    session = {
        "_id": str(uuid4()),
        "title": "New chat",
        "summary": "",
        "summary_seq": 0,
        "message_count": 0,
        "created_at": now,
        "updated_at": now,
    }
    sessions.insert_one(session)
    return session


def list_chat_sessions(sessions: Collection) -> list[dict[str, Any]]:
    return list(
        sessions.find(
            {},
            {"title": 1, "created_at": 1, "updated_at": 1, "message_count": 1},
        )
        .sort("updated_at", -1)
        .limit(50)
    )


def get_chat_session(sessions: Collection, session_id: str) -> dict[str, Any] | None:
    return sessions.find_one({"_id": session_id})


def get_chat_messages(messages: Collection, session_id: str) -> list[dict[str, Any]]:
    stored_messages = list(
        messages.find({"session_id": session_id})
        .sort("sequence", -1)
        .limit(100)
    )
    return list(reversed(stored_messages))


def _append_message(
    sessions: Collection,
    messages: Collection,
    session_id: str,
    role: str,
    content: str,
) -> None:
    now = _utc_now()
    session = sessions.find_one_and_update(
        {"_id": session_id},
        {
            "$inc": {"message_count": 1},
            "$set": {"updated_at": now},
        },
        return_document=True,
    )
    if not session:
        raise ValueError("Chat session no longer exists")

    messages.insert_one(
        {
            "session_id": session_id,
            "sequence": session["message_count"],
            "role": role,
            "content": content,
            "created_at": now,
        }
    )
    if role == "user" and session.get("title") == "New chat":
        title = content.splitlines()[0][:56].strip() or "New chat"
        sessions.update_one(
            {"_id": session_id, "title": "New chat"},
            {"$set": {"title": title}},
        )


def _compact_history(
    session: dict[str, Any],
    sessions: Collection,
    stored_messages: list[dict[str, Any]],
    model,
) -> tuple[str, list[dict[str, Any]]]:
    summary = str(session.get("summary", ""))
    history = [
        message
        for message in stored_messages
        if message["sequence"] > session.get("summary_seq", 0)
    ]
    history_size = sum(len(message["content"]) for message in history)
    if history_size <= MAX_HISTORY_CHARS or len(history) <= RECENT_MESSAGES_TO_KEEP:
        return summary, history

    messages_to_summarize = history[:-RECENT_MESSAGES_TO_KEEP]
    transcript = "\n".join(
        f'{message["role"].capitalize()}: {message["content"]}'
        for message in messages_to_summarize
    )
    result = model.invoke(
        [
            SystemMessage(content=CHAT_SUMMARY_PROMPT),
            HumanMessage(
                content=(
                    f"Existing conversation summary:\n{summary or '(none)'}\n\n"
                    f"Conversation to incorporate:\n{transcript}"
                )
            ),
        ]
    )
    summary = _message_text(result.content)
    summary_seq = messages_to_summarize[-1]["sequence"]
    sessions.update_one(
        {"_id": session["_id"]},
        {"$set": {"summary": summary, "summary_seq": summary_seq}},
    )
    return summary, history[-RECENT_MESSAGES_TO_KEEP:]


@lru_cache(maxsize=1)
def _get_embedder():
    return create_embedder()


def _create_tools(
    mongodb_uri: str,
    tavily_api_key: str,
):
    @tool
    def find_emails(
        category: str | None = None,
        sender: str | None = None,
        organization: str | None = None,
        keyword: str | None = None,
        limit: int = 5,
    ) -> str:
        """Fetch recent email summaries for exact filters such as category, sender, or organization.

        Use this for requests like "show my last five promotions" or when the
        user names an email sender or company. Categories must be exactly one
        of Jobs and Internships, Interviews and Assessments, Applications and
        Submissions, Newsletters and Updates, Promotions and Offers, or Other.
        Use search_email_content instead when the request describes a topic in
        natural language.
        """
        try:
            supabase_url = os.getenv("SUPABASE_URL", "")
            supabase_key = os.getenv("SUPABASE_KEY", "")
            if not supabase_url or not supabase_key:
                return "Email database search requires SUPABASE_URL and SUPABASE_KEY."
            results = search_email_summaries(
                create_client(supabase_url, supabase_key),
                category=category,
                sender=sender,
                organization=organization,
                keyword=keyword,
                limit=min(max(limit, 1), 10),
            )
        except (SupabaseAPIError, HttpxError, ValueError, OSError) as exc:
            logger.exception("Could not query email summaries")
            return f"Email database query failed: {exc}"
        if not results:
            return "No email summaries matched those filters."
        return json.dumps(results, ensure_ascii=False, default=str)

    @tool
    def search_email_content(query: str, limit: int = 5) -> str:
        """Search email summaries by semantic meaning when the user asks about an email topic.

        Use this only when email content is needed and the answer is not already
        present in the conversation. The MongoDB email_vector_index must exist.
        """
        mongo_client = None
        try:
            mongo_client = MongoClient(mongodb_uri, serverSelectionTimeoutMS=5000)
            mongo_client.admin.command("ping")
            collection = mongo_client[DATABASE_NAME]["email_vectors"]
            results = search_emails(
                collection,
                _get_embedder(),
                query,
                limit=min(max(limit, 1), 10),
            )
        except (PyMongoError, OSError, RuntimeError, ValueError) as exc:
            logger.exception("Could not search email vectors")
            return (
                "Email semantic search failed. Check MongoDB connectivity and "
                f"the Atlas vector index '{VECTOR_INDEX_NAME}'. Details: {exc}"
            )
        finally:
            if mongo_client is not None:
                mongo_client.close()
        if not results:
            return "No relevant emails were found."
        return json.dumps(results, ensure_ascii=False, default=str)

    @tool
    def search_the_web(query: str, max_results: int = 5) -> str:
        """Search current public web information when the user asks about recent facts or explicitly requests web sources."""
        if not tavily_api_key:
            return "Web search is unavailable because TAVILY_API_KEY is not configured."
        payload = json.dumps(
            {
                "api_key": tavily_api_key,
                "query": query,
                "max_results": min(max(max_results, 1), 5),
            }
        ).encode("utf-8")
        request = Request(
            "https://api.tavily.com/search",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urlopen(request, timeout=20) as response:
                data = json.loads(response.read())
        except (HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
            logger.exception("Tavily web search failed")
            return f"Web search failed: {exc}"

        results = [
            {
                "title": result.get("title", ""),
                "url": result.get("url", ""),
                "content": str(result.get("content", ""))[:1800],
            }
            for result in data.get("results", [])
        ]
        return json.dumps(results, ensure_ascii=False)

    return [find_emails, search_email_content, search_the_web]


def run_chat_turn(
    sessions: Collection,
    messages_collection: Collection,
    mongodb_uri: str,
    tavily_api_key: str,
    session_id: str,
    user_message: str,
) -> str:
    session = get_chat_session(sessions, session_id)
    if not session:
        raise ValueError("Chat session was not found")
    if not user_message.strip():
        raise ValueError("Message cannot be empty")
    if len(user_message) > MAX_MESSAGE_LENGTH:
        raise ValueError(f"Message must be {MAX_MESSAGE_LENGTH} characters or fewer")

    groq_api_key = os.getenv("GROQ_API_KEY", "")
    groq_model = os.getenv("GROQ_MODEL", "")
    if not groq_api_key or not groq_model:
        raise RuntimeError("GROQ_API_KEY and GROQ_MODEL must be set in .env")

    model = create_llm(groq_model, groq_api_key)
    stored_messages = get_chat_messages(messages_collection, session_id)
    summary, history = _compact_history(session, sessions, stored_messages, model)
    system_prompt = CHAT_SYSTEM_PROMPT
    if summary:
        system_prompt += f"\n\nSummary of earlier turns:\n{summary}"

    agent_messages: list[BaseMessage] = [SystemMessage(content=system_prompt)]
    agent_messages.extend(
        HumanMessage(content=message["content"])
        if message["role"] == "user"
        else AIMessage(content=message["content"])
        for message in history
    )
    agent_messages.append(HumanMessage(content=user_message))

    tools = _create_tools(
        mongodb_uri,
        tavily_api_key,
    )
    tool_map = {registered_tool.name: registered_tool for registered_tool in tools}
    agent = model.bind_tools(tools)
    answer = ""
    for _ in range(MAX_TOOL_ROUNDS):
        response = agent.invoke(agent_messages)
        agent_messages.append(response)
        if not response.tool_calls:
            answer = _message_text(response.content)
            break
        for tool_call in response.tool_calls:
            registered_tool = tool_map.get(tool_call["name"])
            if registered_tool is None:
                tool_result = "The requested tool is not available."
            else:
                tool_result = registered_tool.invoke(tool_call["args"])
            agent_messages.append(
                ToolMessage(
                    content=str(tool_result),
                    tool_call_id=tool_call["id"],
                )
            )
    else:
        response = model.invoke(agent_messages)
        answer = _message_text(response.content)

    if not answer.strip():
        raise GroqError("The chat model returned an empty answer")

    _append_message(sessions, messages_collection, session_id, "user", user_message)
    _append_message(sessions, messages_collection, session_id, "assistant", answer)
    return answer
