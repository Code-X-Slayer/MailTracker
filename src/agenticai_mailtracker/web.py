from __future__ import annotations

import os
import re
from datetime import date, datetime, timedelta, timezone
from threading import Lock, Thread
from typing import Any

from dotenv import load_dotenv
from flask import Flask, jsonify, render_template, request
from groq import GroqError
from httpx import HTTPError as HttpxError
from postgrest.exceptions import APIError as SupabaseAPIError
from pymongo.errors import PyMongoError
from supabase import Client, create_client

from agenticai_mailtracker.chat import (
    MAX_MESSAGE_LENGTH,
    create_chat_session,
    get_chat_collections,
    get_chat_messages,
    get_chat_session,
    list_chat_sessions,
    run_chat_turn,
)
from agenticai_mailtracker.daily_brief import (
    generate_daily_brief,
    get_latest_daily_brief,
)
from agenticai_mailtracker.database import (
    EMAIL_CATEGORIES,
    get_latest_email_date,
    get_scrape_state,
    list_emails,
    save_scrape_state,
)
from agenticai_mailtracker.main import scrape_emails

CATEGORIES = list(EMAIL_CATEGORIES)
PAGE_SIZE = 10

app = Flask(__name__)
load_dotenv()

_job_lock = Lock()
_job_status: dict[str, object] = {
    "running": False,
    "state": "idle",
    "message": "",
    "result": None,
}


def get_supabase_client() -> Client:
    url = os.getenv("SUPABASE_URL", "")
    key = os.getenv("SUPABASE_KEY", "")
    if not url or not key:
        raise RuntimeError("SUPABASE_URL and SUPABASE_KEY must be set in .env")
    return create_client(url, key)


def _serialize_session(session: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": session["_id"],
        "title": session.get("title", "New chat"),
        "created_at": session["created_at"].isoformat(),
        "updated_at": session["updated_at"].isoformat(),
        "message_count": session.get("message_count", 0),
    }


def _serialize_message(message: dict[str, Any]) -> dict[str, Any]:
    return {
        "role": message["role"],
        "content": message["content"],
        "created_at": message["created_at"].isoformat(),
    }


def _serialize_brief(brief: dict[str, Any]) -> dict[str, Any]:
    result = {key: value for key, value in brief.items() if key != "_id"}
    for key in ("generated_at", "window_start", "window_end"):
        value = result.get(key)
        if isinstance(value, datetime):
            result[key] = value.isoformat()
    return result


def _missing_scrape_state_table(exc: SupabaseAPIError) -> bool:
    return getattr(exc, "code", None) in {"PGRST205", "42P01"}


def _supabase_state_error(exc: SupabaseAPIError) -> str:
    if _missing_scrape_state_table(exc):
        return (
            "Supabase table public.scrape_state is missing. Run the "
            "scrape_state CREATE TABLE SQL in README.md, then reload."
        )
    return str(exc)


def get_suggested_start(client: Client, saved_state: dict[str, Any] | None) -> date:
    if saved_state:
        return date.fromisoformat(saved_state["last_scraped_until"])
    return get_latest_email_date(client) or date.today() - timedelta(days=1)


@app.get("/")
def home():
    return render_template("index.html")


@app.get("/api/emails")
def emails():
    category = request.args.get("category", "")
    if category not in CATEGORIES:
        return jsonify({"error": "Choose a valid email category."}), 400

    try:
        page = int(request.args.get("page", "1"))
    except ValueError:
        return jsonify({"error": "Page must be a positive number."}), 400
    if page < 1:
        return jsonify({"error": "Page must be a positive number."}), 400

    sort = request.args.get("sort", "newest")
    if sort not in {"newest", "oldest"}:
        return jsonify({"error": "Sort must be newest or oldest."}), 400

    try:
        result = list_emails(get_supabase_client(), category, page, PAGE_SIZE, sort)
    except (RuntimeError, SupabaseAPIError, HttpxError, ValueError) as exc:
        return jsonify({"error": str(exc)}), 502

    return jsonify(
        {
            **result,
            "page": page,
            "page_size": PAGE_SIZE,
            "has_more": result["total"] > page * PAGE_SIZE,
        }
    )


@app.get("/api/brief")
def daily_brief():
    mongodb_uri = os.getenv("MONGODB_URI", "")
    if not mongodb_uri:
        return jsonify({"error": "MONGODB_URI must be set in .env"}), 503
    try:
        brief = get_latest_daily_brief(mongodb_uri)
    except PyMongoError as exc:
        return jsonify({"error": f"Could not load the saved brief: {exc}"}), 502
    return jsonify({"brief": _serialize_brief(brief) if brief else None})


@app.post("/api/brief/generate")
def generate_brief():
    mongodb_uri = os.getenv("MONGODB_URI", "")
    groq_api_key = os.getenv("GROQ_API_KEY", "")
    groq_model = os.getenv("GROQ_MODEL", "")
    if not mongodb_uri or not groq_api_key or not groq_model:
        return jsonify(
            {
                "error": (
                    "MONGODB_URI, GROQ_API_KEY, and GROQ_MODEL must be set in .env."
                )
            }
        ), 503
    try:
        brief = generate_daily_brief(
            get_supabase_client(),
            mongodb_uri,
            groq_model,
            groq_api_key,
        )
    except (
        GroqError,
        PyMongoError,
        SupabaseAPIError,
        HttpxError,
        OSError,
        RuntimeError,
        ValueError,
    ) as exc:
        return jsonify({"error": f"Could not generate the last-24-hours brief: {exc}"}), 502
    return jsonify({"brief": _serialize_brief(brief)})


@app.get("/api/state")
def state():
    try:
        client = get_supabase_client()
        saved_state = get_scrape_state(client)
        suggested_start = get_suggested_start(client, saved_state)
    except SupabaseAPIError as exc:
        status_code = 503 if _missing_scrape_state_table(exc) else 502
        return jsonify({"error": _supabase_state_error(exc)}), status_code
    except (RuntimeError, HttpxError, ValueError) as exc:
        return jsonify({"error": str(exc)}), 502

    return jsonify(
        {
            "last_scraped_at": saved_state.get("last_scraped_at") if saved_state else None,
            "last_scraped_from": saved_state.get("last_scraped_from") if saved_state else None,
            "last_scraped_until": saved_state.get("last_scraped_until") if saved_state else None,
            "suggested_since": suggested_start.isoformat(),
            "today": date.today().isoformat(),
        }
    )


def _run_scrape(since: date, until: date) -> None:
    try:
        result = scrape_emails(since, until)
        save_scrape_state(
            get_supabase_client(),
            since,
            until,
            datetime.now(timezone.utc),
        )
        with _job_lock:
            _job_status.update(
                {
                    "running": False,
                    "state": "complete",
                    "message": "Scrape finished successfully.",
                    "result": result,
                }
            )
    except (RuntimeError, SupabaseAPIError, HttpxError, ValueError) as exc:
        message = _supabase_state_error(exc) if isinstance(exc, SupabaseAPIError) else str(exc)
        with _job_lock:
            _job_status.update(
                {
                    "running": False,
                    "state": "failed",
                    "message": message,
                    "result": None,
                }
            )


@app.post("/api/scrape")
def start_scrape():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "A JSON body with a start date is required."}), 400
    since_value = data.get("since", "")
    if not isinstance(since_value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", since_value):
        return jsonify({"error": "Start date must use YYYY-MM-DD format."}), 400
    try:
        since = date.fromisoformat(since_value)
    except ValueError:
        return jsonify({"error": "Start date must be a real calendar date."}), 400

    until = date.today()
    if since > until:
        return jsonify({"error": "Start date cannot be after today."}), 400

    with _job_lock:
        if _job_status["running"]:
            return jsonify({"error": "A scrape is already running."}), 409
        _job_status.update(
            {
                "running": True,
                "state": "running",
                "message": f"Scraping {since} through {until}...",
                "result": None,
            }
        )

    Thread(target=_run_scrape, args=(since, until), daemon=True).start()
    return jsonify({"state": "running", "since": since.isoformat(), "until": until.isoformat()}), 202


@app.get("/api/scrape/status")
def scrape_status():
    with _job_lock:
        return jsonify(dict(_job_status))


@app.get("/api/chats")
def chats():
    mongo_client = None
    try:
        mongodb_uri = os.getenv("MONGODB_URI", "")
        if not mongodb_uri:
            raise RuntimeError("MONGODB_URI must be set in .env")
        mongo_client, sessions, _ = get_chat_collections(mongodb_uri)
        mongo_client.admin.command("ping")
        result = [_serialize_session(item) for item in list_chat_sessions(sessions)]
    except (PyMongoError, OSError, RuntimeError, ValueError) as exc:
        return jsonify({"error": str(exc)}), 502
    finally:
        if mongo_client is not None:
            mongo_client.close()
    return jsonify({"chats": result})


@app.post("/api/chats")
def new_chat():
    mongo_client = None
    try:
        mongodb_uri = os.getenv("MONGODB_URI", "")
        if not mongodb_uri:
            raise RuntimeError("MONGODB_URI must be set in .env")
        mongo_client, sessions, _ = get_chat_collections(mongodb_uri)
        mongo_client.admin.command("ping")
        session = create_chat_session(sessions)
    except (PyMongoError, OSError, RuntimeError, ValueError) as exc:
        return jsonify({"error": str(exc)}), 502
    finally:
        if mongo_client is not None:
            mongo_client.close()
    return jsonify({"chat": _serialize_session(session)}), 201


@app.get("/api/chats/<session_id>")
def chat_detail(session_id: str):
    mongo_client = None
    try:
        mongodb_uri = os.getenv("MONGODB_URI", "")
        if not mongodb_uri:
            raise RuntimeError("MONGODB_URI must be set in .env")
        mongo_client, sessions, messages = get_chat_collections(mongodb_uri)
        mongo_client.admin.command("ping")
        session = get_chat_session(sessions, session_id)
        if not session:
            return jsonify({"error": "Chat session was not found."}), 404
        result = {
            "chat": _serialize_session(session),
            "messages": [
                _serialize_message(message)
                for message in get_chat_messages(messages, session_id)
            ],
        }
    except (PyMongoError, OSError, RuntimeError, ValueError) as exc:
        return jsonify({"error": str(exc)}), 502
    finally:
        if mongo_client is not None:
            mongo_client.close()
    return jsonify(result)


@app.post("/api/chats/<session_id>/messages")
def send_chat_message(session_id: str):
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "A JSON body with a message is required."}), 400
    message = data.get("message")
    if not isinstance(message, str) or not message.strip():
        return jsonify({"error": "Message cannot be empty."}), 400
    if len(message) > MAX_MESSAGE_LENGTH:
        return jsonify(
            {"error": f"Message must be {MAX_MESSAGE_LENGTH} characters or fewer."}
        ), 400

    mongo_client = None
    try:
        mongodb_uri = os.getenv("MONGODB_URI", "")
        if not mongodb_uri:
            raise RuntimeError("MONGODB_URI must be set in .env")
        mongo_client, sessions, messages = get_chat_collections(mongodb_uri)
        mongo_client.admin.command("ping")
        answer = run_chat_turn(
            sessions,
            messages,
            mongodb_uri,
            os.getenv("TAVILY_API_KEY", ""),
            session_id,
            message.strip(),
        )
    except (
        GroqError,
        PyMongoError,
        SupabaseAPIError,
        HttpxError,
        OSError,
        RuntimeError,
        ValueError,
    ) as exc:
        return jsonify({"error": str(exc)}), 502
    finally:
        if mongo_client is not None:
            mongo_client.close()
    return jsonify({"answer": answer})


def main() -> None:
    app.run(host="127.0.0.1", port=5000, debug=False)


if __name__ == "__main__":
    main()
