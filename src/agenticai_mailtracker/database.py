from datetime import date, datetime
from typing import Any

from postgrest.types import CountMethod
from supabase import Client

from agenticai_mailtracker.llm import EmailSummary

EMAIL_CATEGORIES = (
    "Jobs and Internships",
    "Interviews and Assessments",
    "Applications and Submissions",
    "Newsletters and Updates",
    "Promotions and Offers",
    "Other",
)


def make_email_record(gmail_message_id: str, summary: EmailSummary) -> dict[str, Any]:
    searchable_text = " ".join(
        value
        for value in [
            summary.subject,
            summary.sender_name or "",
            summary.sender_email or "",
            summary.summary,
            summary.organization or "",
            *summary.important_details,
            *summary.important_dates,
        ]
        if value
    )
    row = summary.model_dump()
    row["gmail_message_id"] = gmail_message_id
    row["searchable_text"] = searchable_text
    return row


def store_email(client: Client, gmail_message_id: str, summary: EmailSummary) -> bool:
    row = make_email_record(gmail_message_id, summary)
    response = (
        client.table("email_summaries")
        .upsert(
            row,
            on_conflict="gmail_message_id",
            ignore_duplicates=True,
        )
        .select("gmail_message_id")
        .execute()
    )
    return bool(response.data)


def list_emails(
    client: Client,
    category: str,
    page: int,
    page_size: int,
    sort: str,
) -> dict[str, Any]:
    response = (
        client.table("email_summaries")
        .select("*", count=CountMethod.exact)
        .eq("category", category)
        .order("received_at", desc=sort == "newest")
        .range((page - 1) * page_size, page * page_size - 1)
        .execute()
    )
    return {"emails": response.data, "total": response.count or 0}


def search_email_summaries(
    client: Client,
    category: str | None = None,
    sender: str | None = None,
    organization: str | None = None,
    keyword: str | None = None,
    limit: int = 5,
) -> list[dict[str, Any]]:
    if limit < 1:
        raise ValueError("limit must be at least 1")
    if category and category not in EMAIL_CATEGORIES:
        raise ValueError("Choose a valid email category")

    query = (
        client.table("email_summaries")
        .select(
            "gmail_message_id,subject,sender_name,sender_email,received_at,"
            "summary,category,important_details,organization,important_dates"
        )
        .order("received_at", desc=True)
        .limit(min(limit, 10))
    )
    if category:
        query = query.eq("category", category)
    if sender:
        if "@" in sender:
            query = query.eq("sender_email", sender)
        else:
            query = query.ilike("sender_name", f"%{sender}%")
    if organization:
        query = query.ilike("organization", f"%{organization}%")
    if keyword:
        query = query.ilike("searchable_text", f"%{keyword}%")

    response = query.execute()
    records: list[dict[str, Any]] = []
    for record in response.data:
        if not isinstance(record, dict):
            raise ValueError("Supabase returned an invalid email record")
        records.append(dict(record))
    return records


def get_emails_received_between(
    client: Client,
    since: datetime,
    until: datetime,
) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    page_size = 500
    offset = 0
    fields = (
        "gmail_message_id,subject,sender_name,sender_email,received_at,summary,"
        "category,important_details,organization,important_dates"
    )
    while True:
        response = (
            client.table("email_summaries")
            .select(fields)
            .gte("received_at", since.isoformat())
            .lte("received_at", until.isoformat())
            .order("received_at", desc=True)
            .range(offset, offset + page_size - 1)
            .execute()
        )
        for record in response.data:
            if not isinstance(record, dict):
                raise ValueError("Supabase returned an invalid email record")
            records.append(dict(record))
        if len(response.data) < page_size:
            return records
        offset += page_size


def get_scrape_state(client: Client) -> dict[str, Any] | None:
    response = (
        client.table("scrape_state")
        .select("*")
        .eq("key", "email_scrape")
        .limit(1)
        .execute()
    )
    if not response.data:
        return None
    state = response.data[0]
    if not isinstance(state, dict):
        raise ValueError("Supabase returned an invalid scrape state")
    return state


def get_latest_email_date(client: Client) -> date | None:
    response = (
        client.table("email_summaries")
        .select("received_at")
        .order("received_at", desc=True)
        .limit(1)
        .execute()
    )
    if not response.data:
        return None
    record = response.data[0]
    if not isinstance(record, dict) or not isinstance(record.get("received_at"), str):
        raise ValueError("Supabase returned an invalid email date")
    return date.fromisoformat(record["received_at"][:10])


def save_scrape_state(
    client: Client,
    since: date,
    until: date,
    scraped_at: datetime,
) -> None:
    client.table("scrape_state").upsert(
        {
            "key": "email_scrape",
            "last_scraped_at": scraped_at.isoformat(),
            "last_scraped_from": since.isoformat(),
            "last_scraped_until": until.isoformat(),
        },
        on_conflict="key",
    ).execute()
