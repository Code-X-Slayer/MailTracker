from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any

from groq import GroqError
from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field
from pymongo import MongoClient
from pymongo.collection import Collection
from supabase import Client

from agenticai_mailtracker.database import EMAIL_CATEGORIES, get_emails_received_between
from agenticai_mailtracker.llm import create_llm
from agenticai_mailtracker.prompts import DAILY_BRIEF_PROMPT
from agenticai_mailtracker.rag import DATABASE_NAME

DAILY_BRIEFS_COLLECTION = "daily_briefs"


class CategoryInsight(BaseModel):
    category: str
    overview: str
    key_points: list[str] = Field(default_factory=list)


class DailyBriefInsights(BaseModel):
    overview: str
    highlights: list[str] = Field(default_factory=list)
    action_items: list[str] = Field(default_factory=list)
    category_insights: list[CategoryInsight] = Field(default_factory=list)


def _email_context(emails: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "subject": email["subject"],
            "sender": email.get("sender_name") or email.get("sender_email") or "Unknown",
            "sender_email": email.get("sender_email"),
            "received_at": email["received_at"],
            "category": email["category"],
            "organization": email.get("organization"),
            "summary": email["summary"],
            "important_details": email.get("important_details") or [],
            "important_dates": email.get("important_dates") or [],
        }
        for email in emails
    ]


def _generate_insights(
    emails: list[dict[str, Any]],
    model_name: str,
    api_key: str,
) -> DailyBriefInsights:
    if not emails:
        return DailyBriefInsights(
            overview="No emails were received in the last 24 hours.",
        )

    model = create_llm(model_name, api_key).with_structured_output(DailyBriefInsights)
    result = model.invoke(
        [
            SystemMessage(content=DAILY_BRIEF_PROMPT),
            HumanMessage(
                content=json.dumps(_email_context(emails), ensure_ascii=False)
            ),
        ]
    )
    if not isinstance(result, DailyBriefInsights):
        raise GroqError("Groq did not return the expected daily brief")
    return result


def _category_sections(
    emails: list[dict[str, Any]],
    insights: DailyBriefInsights,
) -> list[dict[str, Any]]:
    email_groups = {category: [] for category in EMAIL_CATEGORIES}
    for email in emails:
        category = email.get("category")
        if category not in email_groups:
            raise ValueError(f"Unexpected email category: {category}")
        email_groups[category].append(email)

    insight_groups = {
        insight.category: insight for insight in insights.category_insights
    }
    return [
        {
            "category": category,
            "count": len(email_groups[category]),
            "overview": (
                insight_groups[category].overview
                if category in insight_groups
                else "No additional highlights."
            ),
            "key_points": (
                insight_groups[category].key_points
                if category in insight_groups
                else []
            ),
            "emails": email_groups[category],
        }
        for category in EMAIL_CATEGORIES
    ]


def generate_daily_brief(
    supabase_client: Client,
    mongodb_uri: str,
    model_name: str,
    api_key: str,
) -> dict[str, Any]:
    generated_at = datetime.now(timezone.utc)
    window_start = generated_at - timedelta(hours=24)
    emails = get_emails_received_between(supabase_client, window_start, generated_at)
    insights = _generate_insights(emails, model_name, api_key)
    brief = {
        "_id": "latest",
        "generated_at": generated_at,
        "window_start": window_start,
        "window_end": generated_at,
        "overview": insights.overview,
        "highlights": insights.highlights,
        "action_items": insights.action_items,
        "total_emails": len(emails),
        "categories": _category_sections(emails, insights),
    }

    client = MongoClient(mongodb_uri, serverSelectionTimeoutMS=5000)
    try:
        client.admin.command("ping")
        collection: Collection = client[DATABASE_NAME][DAILY_BRIEFS_COLLECTION]
        collection.replace_one({"_id": "latest"}, brief, upsert=True)
    finally:
        client.close()
    return brief


def get_latest_daily_brief(mongodb_uri: str) -> dict[str, Any] | None:
    client = MongoClient(mongodb_uri, serverSelectionTimeoutMS=5000)
    try:
        client.admin.command("ping")
        collection: Collection = client[DATABASE_NAME][DAILY_BRIEFS_COLLECTION]
        return collection.find_one({"_id": "latest"})
    finally:
        client.close()
