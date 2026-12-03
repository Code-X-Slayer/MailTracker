from __future__ import annotations

import argparse
import email
import email.utils
import html
import imaplib
import os
import re
import sys
from datetime import date, datetime, timedelta
from email.header import decode_header, make_header
from email.message import Message
from pathlib import Path
from typing import Any, TypedDict

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dotenv import load_dotenv
from groq import GroqError
from httpx import HTTPError as HttpxError
from langchain_core.exceptions import OutputParserException
from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import ValidationError
from postgrest.exceptions import APIError as SupabaseAPIError
from pymongo.errors import PyMongoError
from supabase import Client, create_client

from agenticai_mailtracker.database import make_email_record, store_email
from agenticai_mailtracker.llm import EmailSummary, create_llm
from agenticai_mailtracker.prompts import SYSTEM_PROMPT
from agenticai_mailtracker.rag import (
    create_embedder,
    create_vector_collection,
    store_email_vectors,
)


class FetchedEmail(TypedDict):
    gmail_message_id: str
    subject: str
    sender_name: str | None
    sender_email: str | None
    received_at: str
    body: str


class ScrapeError(RuntimeError):
    pass


def decode_header_value(value: str) -> str:
    return str(make_header(decode_header(value)))


def get_text_body(message: Message) -> str:
    text_parts: list[str] = []
    html_parts: list[str] = []

    for part in message.walk():
        if part.get_content_disposition() == "attachment":
            continue
        content_type = part.get_content_type()
        if content_type not in {"text/plain", "text/html"}:
            continue

        payload = part.get_payload(decode=True)
        if not isinstance(payload, bytes) or not payload:
            continue
        charset = part.get_content_charset() or "utf-8"
        try:
            content = payload.decode(charset, errors="replace")
        except LookupError:
            content = payload.decode("utf-8", errors="replace")

        if content_type == "text/plain":
            text_parts.append(content)
        else:
            html_parts.append(content)

    if text_parts:
        return "\n".join(text_parts)
    if html_parts:
        html_text = re.sub(r"<[^>]*>", " ", "\n".join(html_parts))
        return re.sub(r"\s+", " ", html.unescape(html_text)).strip()
    return ""


def fetch_emails(username: str, password: str, since: date, until: date) -> list[FetchedEmail]:
    connection = imaplib.IMAP4_SSL("imap.gmail.com")

    try:
        status, _ = connection.login(username, password)
        if status != "OK":
            raise imaplib.IMAP4.error("Gmail login failed")

        status, _ = connection.select('"[Gmail]/All Mail"', readonly=True)
        if status != "OK":
            raise imaplib.IMAP4.error('Could not open Gmail "[Gmail]/All Mail"')

        status, results = connection.uid(
            "search",
            None,  # type: ignore[arg-type]  # IMAP SEARCH uses None to omit CHARSET.
            "SINCE",
            since.strftime("%d-%b-%Y"),
            "BEFORE",
            (until + timedelta(days=1)).strftime("%d-%b-%Y"),
        )
        if status != "OK":
            raise imaplib.IMAP4.error("Gmail search failed")

        emails: list[FetchedEmail] = []
        message_uids = results[0].split() if results and results[0] else []
        for uid in message_uids:
            status, response = connection.uid(
                "fetch",
                uid,
                "(X-GM-MSGID X-GM-LABELS INTERNALDATE BODY.PEEK[])",
            )
            if status != "OK":
                raise imaplib.IMAP4.error(f"Could not fetch Gmail message UID {uid.decode()}")

            message_data = next(
                (item for item in response if isinstance(item, tuple)),
                None,
            )
            if not message_data:
                raise imaplib.IMAP4.error(f"Gmail returned no data for UID {uid.decode()}")

            metadata, raw_message = message_data
            if re.search(rb"\\Sent(?=[ )])", metadata):
                continue

            gmail_id = re.search(rb"X-GM-MSGID\s+(\d+)", metadata)
            received_date = re.search(rb'INTERNALDATE "([^"]+)"', metadata)
            if not gmail_id or not received_date:
                raise imaplib.IMAP4.error(
                    f"Gmail message UID {uid.decode()} is missing its stable ID or received date"
                )

            message = email.message_from_bytes(raw_message)
            sender_name, sender_email = email.utils.parseaddr(message.get("From", ""))
            received_at = datetime.strptime(
                received_date.group(1).decode(),
                "%d-%b-%Y %H:%M:%S %z",
            ).isoformat()
            emails.append(
                {
                    "gmail_message_id": gmail_id.group(1).decode(),
                    "subject": decode_header_value(message.get("Subject", "")),
                    "sender_name": decode_header_value(sender_name) or None,
                    "sender_email": sender_email or None,
                    "received_at": received_at,
                    "body": get_text_body(message),
                }
            )
        return emails
    finally:
        try:
            connection.logout()
        except (imaplib.IMAP4.error, OSError) as exc:
            print(f"Warning: Gmail connection did not close cleanly: {exc}", file=sys.stderr)


def parse_date(value: str) -> date:
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise argparse.ArgumentTypeError("date must use YYYY-MM-DD format")
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("date must use YYYY-MM-DD format") from exc


def get_date_range() -> tuple[date, date]:
    parser = argparse.ArgumentParser(description="Fetch and summarize Gmail messages.")
    parser.add_argument(
        "--since",
        type=parse_date,
        help="inclusive start date in YYYY-MM-DD format (defaults to yesterday)",
    )
    parser.add_argument(
        "--until",
        type=parse_date,
        help="inclusive end date in YYYY-MM-DD format (defaults to today when --since is used)",
    )
    args = parser.parse_args()

    if args.since is None and args.until is not None:
        parser.error("--until requires --since")
    if args.since is None:
        yesterday = date.today() - timedelta(days=1)
        return yesterday, yesterday

    since = args.since
    until = args.until or date.today()
    if until < since:
        parser.error("--until must be the same as or later than --since")
    if until == date.max:
        parser.error("--until cannot be 9999-12-31")
    return since, until


def summarize_email(model, email_data: FetchedEmail) -> EmailSummary:
    prompt = f"""Subject: {email_data["subject"]}
Sender name: {email_data["sender_name"] or ""}
Sender email: {email_data["sender_email"] or ""}
Received at: {email_data["received_at"]}

Email body:
{email_data["body"][:30000]}
"""
    result = model.invoke(
        [
            SystemMessage(content=SYSTEM_PROMPT),
            HumanMessage(content=prompt),
        ]
    )
    if not isinstance(result, EmailSummary):
        raise OutputParserException("Groq did not return the expected structured email")
    return result.model_copy(
        update={
            "subject": email_data["subject"],
            "sender_name": email_data["sender_name"],
            "sender_email": email_data["sender_email"],
            "received_at": email_data["received_at"],
        }
    )


def scrape_emails(since: date, until: date) -> dict[str, int]:
    load_dotenv()
    username = os.getenv("MAIL_USERNAME", "")
    password = os.getenv("MAIL_PASSWORD") or os.getenv("MAIl_PASSWORD", "")
    groq_api_key = os.getenv("GROQ_API_KEY", "")
    groq_model = os.getenv("GROQ_MODEL", "")
    supabase_url = os.getenv("SUPABASE_URL", "")
    supabase_key = os.getenv("SUPABASE_KEY", "")
    mongodb_uri = os.getenv("MONGODB_URI", "")

    required_values = {
        "MAIL_USERNAME": username,
        "MAIL_PASSWORD": password,
        "GROQ_API_KEY": groq_api_key,
        "GROQ_MODEL": groq_model,
        "SUPABASE_URL": supabase_url,
        "SUPABASE_KEY": supabase_key,
        "MONGODB_URI": mongodb_uri,
    }
    missing = [name for name, value in required_values.items() if not value]
    if missing:
        raise ScrapeError(f"Missing environment variables: {', '.join(missing)}")
    if not os.getenv("MAIL_PASSWORD") and os.getenv("MAIl_PASSWORD"):
        print(
            "Warning: rename MAIl_PASSWORD to MAIL_PASSWORD in .env when convenient.",
            file=sys.stderr,
        )

    try:
        emails = fetch_emails(username, password, since, until)
    except (imaplib.IMAP4.error, OSError, TimeoutError) as exc:
        raise ScrapeError(f"Could not fetch Gmail messages: {exc}") from exc

    client: Client = create_client(supabase_url, supabase_key)
    structured_model = create_llm(groq_model, groq_api_key).with_structured_output(
        EmailSummary
    )
    inserted = 0
    duplicates = 0
    failures = 0
    new_email_records: list[dict[str, Any]] = []

    for email_data in emails:
        try:
            summary = summarize_email(structured_model, email_data)
        except (GroqError, OutputParserException, ValidationError, ValueError) as exc:
            print(
                f"Could not summarize Gmail message {email_data['gmail_message_id']}: {exc}",
                file=sys.stderr,
            )
            failures += 1
            continue

        try:
            if store_email(client, email_data["gmail_message_id"], summary):
                inserted += 1
                new_email_records.append(
                    make_email_record(email_data["gmail_message_id"], summary)
                )
            else:
                duplicates += 1
        except (SupabaseAPIError, HttpxError) as exc:
            raise ScrapeError(
                f"Could not store Gmail message {email_data['gmail_message_id']}: {exc}"
            ) from exc

    vectorized = 0
    if new_email_records:
        mongo_client = None
        try:
            mongo_client, collection = create_vector_collection(mongodb_uri)
            mongo_client.admin.command("ping")
            vectorized = store_email_vectors(
                collection,
                create_embedder(),
                new_email_records,
            )
        except (PyMongoError, OSError, RuntimeError, ValueError) as exc:
            raise ScrapeError(
                "Emails were saved to Supabase, but MongoDB embedding failed: "
                f"{exc}. Run backfill_embeddings.py to retry."
            ) from exc
        finally:
            if mongo_client is not None:
                mongo_client.close()

    if failures:
        raise ScrapeError(
            f"{failures} emails could not be summarized. The scrape checkpoint was not advanced."
        )
    return {
        "fetched": len(emails),
        "inserted": inserted,
        "duplicates": duplicates,
        "vectorized": vectorized,
    }


def main() -> int:
    since, until = get_date_range()
    try:
        result = scrape_emails(since, until)
    except ScrapeError as exc:
        print(exc, file=sys.stderr)
        return 1

    print(
        f"Processed {result['fetched']} emails from {since} through {until}: "
        f"{result['inserted']} inserted, {result['duplicates']} already stored, "
        f"{result['vectorized']} embeddings created."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
