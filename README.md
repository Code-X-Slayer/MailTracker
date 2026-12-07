# MailTracker

MailTracker is a local web dashboard that turns Gmail messages into searchable,
categorized summaries. It helps you review important updates, deadlines, job
opportunities, and other inbox activity without storing full email bodies.

> **Privacy note:** Message content is sent to Groq for summarization. Review
> your provider and data-handling requirements before using this project with
> sensitive email.

## What it does

- Fetches messages from Gmail's **All Mail** folder for a date range.
- Summarizes and categorizes each message into six inbox sections.
- Stores summaries in Supabase and avoids duplicate messages on repeat runs.
- Builds local FastEmbed vectors and saves them in MongoDB Atlas for semantic
  email search.
- Provides a local dashboard, a rolling 24-hour brief, and a chat assistant
  that can search saved summaries or (optionally) the public web.

## Output previews

These illustrative screens use synthetic sample content; no real inbox or
account data is shown.

<p align="center">
  <img src="./docs/screenshots/daily-brief.svg" alt="Illustrative MailTracker daily brief dashboard with synthetic content" width="900">
</p>

<p align="center">
  <img src="./docs/screenshots/category-dashboard.svg" alt="Illustrative MailTracker email category dashboard with synthetic content" width="900">
</p>

<p align="center">
  <img src="./docs/screenshots/scrape-emails.svg" alt="Illustrative MailTracker email scraping form" width="900">
</p>

## How it works

```text
Gmail (IMAP)
    -> Groq summarizes and categorizes each message
    -> Supabase stores summary fields (Gmail ID prevents duplicates)
    -> FastEmbed creates a local vector -> MongoDB Atlas stores it
    -> Flask dashboard, daily brief, and chat query the saved data
```

1. Choose a start date in the dashboard or pass a date range to the CLI.
   The end date is inclusive; the dashboard uses today as its end date.
2. MailTracker reads Gmail's All Mail folder, skips sent messages, and asks
   Groq for structured summary fields. Full message bodies are not persisted.
3. New summaries are stored in Supabase. Existing Gmail message IDs are
   skipped, and new summaries are embedded locally with FastEmbed.
4. Browse summaries by category, generate a brief from the previous 24 hours,
   or chat: exact filters use Supabase, meaning-based questions use MongoDB
   Vector Search, and web research uses Tavily when configured.

## Requirements

- Python 3.14 or newer and [uv](https://docs.astral.sh/uv/)
- A Gmail account with IMAP access and an app password
- A Supabase project
- A MongoDB Atlas cluster with Vector Search
- A Groq API key and a model that supports structured output and tool calling
- A Tavily API key only if you want web search in chat

## Quick start

### 1. Install the project

```sh
uv sync
```

### 2. Configure credentials

Create `.env` in the project root:

```dotenv
MAIL_USERNAME=you@gmail.com
MAIL_PASSWORD=your-gmail-app-password
GROQ_API_KEY=your-groq-api-key
GROQ_MODEL=your-tool-capable-groq-model
SUPABASE_URL=https://your-project.supabase.co
SUPABASE_KEY=your-supabase-service-role-key
MONGODB_URI=your-mongodb-atlas-uri
TAVILY_API_KEY=your-tavily-api-key
```

`TAVILY_API_KEY` is optional. Keep all credentials private; in particular, the
Supabase service-role key must never be exposed in browser code or committed.
The Flask app binds to `127.0.0.1` by default.

### 3. Create the Supabase tables

Run this once in the Supabase SQL Editor:

```sql
create table public.email_summaries (
    gmail_message_id text primary key,
    subject text not null,
    sender_name text,
    sender_email text,
    received_at timestamptz not null,
    summary text not null,
    category text not null check (category in (
        'Jobs and Internships',
        'Interviews and Assessments',
        'Applications and Submissions',
        'Newsletters and Updates',
        'Promotions and Offers',
        'Other'
    )),
    important_details jsonb not null default '[]'::jsonb,
    organization text,
    important_dates jsonb not null default '[]'::jsonb,
    searchable_text text not null
);

alter table public.email_summaries enable row level security;

create index email_summaries_sender_email_idx
    on public.email_summaries (sender_email);
create index email_summaries_organization_idx
    on public.email_summaries (organization);
create index email_summaries_category_idx
    on public.email_summaries (category);
create index email_summaries_received_at_idx
    on public.email_summaries (received_at);

create table public.scrape_state (
    key text primary key,
    last_scraped_at timestamptz not null,
    last_scraped_from date not null,
    last_scraped_until date not null
);

alter table public.scrape_state enable row level security;
```

Both tables are needed for the dashboard's scraping and progress features.
The app accesses Supabase with the server-side service-role key in `.env`.

### 4. Set up MongoDB Vector Search

Create the vector index once in Atlas for `mailtracker.email_vectors`:

1. Open **Data Services → Database → Browse Collections** and select
   `mailtracker.email_vectors`.
2. Choose **Search Indexes → Create Search Index → Vector Search**.
3. Name the index `email_vector_index` and use:

```json
{
  "fields": [
    { "type": "vector", "path": "embedding", "numDimensions": 384, "similarity": "cosine" },
    { "type": "filter", "path": "category" },
    { "type": "filter", "path": "sender_email" },
    { "type": "filter", "path": "organization" }
  ]
}
```

Wait for the index status to become **Ready**. MongoDB creates the chat and
daily-brief collections and their indexes automatically.

### 5. Start the dashboard

```sh
uv run agenticai-mailtracker-web
```

Open [http://127.0.0.1:5000](http://127.0.0.1:5000). Use **Scrape emails** to
sync messages; the first suggested start date uses the latest saved email (or
yesterday if none exist). Later suggestions use the last saved scrape range.

## Using the command line

The CLI processes yesterday's messages by default:

```sh
uv run agenticai-mailtracker
```

Pass inclusive ISO dates to scrape a different range:

```sh
uv run agenticai-mailtracker --since 2026-12-01 --until 2026-12-02
uv run agenticai-mailtracker --since 2026-12-01
```

To create vectors for summaries already in Supabase, run the backfill command.
It skips Gmail IDs that already have a vector and is safe to rerun:

```sh
uv run python src/agenticai_mailtracker/backfill_embeddings.py
```

You can also ask a one-off semantic question from the command line:

```sh
uv run python src/agenticai_mailtracker/ask_emails.py \
  "What interviews have been scheduled?"
```

## Features and trade-offs

| Strengths | Trade-offs |
| --- | --- |
| One view for jobs, interviews, applications, newsletters, promotions, and other mail. | Initial setup requires several external services and manual database/index configuration. |
| Summaries, key details, dates, and a rolling daily brief reduce inbox scanning. | Groq-generated summaries and categories can be incomplete or incorrect; verify important dates and decisions. |
| Gmail IDs make repeat scrapes idempotent; scrape progress is saved after a successful run. | Scraping is user-triggered; there is no scheduler or automatic background sync. |
| Local embeddings avoid sending email text to a separate embedding API. | Email content is still sent to Groq for summarization; cloud services are required for storage and chat. |
| Chat combines exact database filters, semantic search, and optional web search. | Semantic search indexes one summary per email, not full email threads or attachments. |

## Current limitations

- Gmail is the only supported mail provider, accessed through IMAP and an app
  password. There is no OAuth sign-in or multi-account support.
- This is a local, single-user app, not an authenticated public service. Do not
  expose it to an untrusted network without adding authentication and access
  controls.
- Scrapes run on demand and process messages one at a time. There is no
  scheduler, retry queue, or built-in review/correction workflow.
- Email attachments are ignored. Semantic retrieval searches extracted
  summaries and details rather than original message bodies.
- MongoDB Atlas Vector Search must be configured manually, and the Groq model
  and API availability affect summaries, briefs, and chat.

## Future scope

- Gmail OAuth, multiple accounts, and support for additional mail providers.
- Scheduled incremental sync with retries, monitoring, and clearer job history.
- User-editable categories, corrected summaries, and feedback-driven quality
  evaluation.
- Better retrieval for long conversations and attachments, with configurable
  retention and deletion controls.
- Authentication, deployment guidance, and automated tests for production use.

## Project layout

```text
src/agenticai_mailtracker/
├── main.py                 # Gmail fetching and CLI scraper
├── database.py             # Supabase access and duplicate handling
├── llm.py, prompts.py      # Groq models, schemas, and prompts
├── rag.py                  # Local embeddings and MongoDB Vector Search
├── daily_brief.py          # Rolling 24-hour brief generation
├── chat.py                 # Chat sessions and search tools
├── web.py                  # Flask app and JSON API
├── templates/index.html    # Dashboard pages
└── static/                 # Browser behavior and styles
```

For the embedding model (`sentence-transformers/all-MiniLM-L6-v2`), vectors
have 384 dimensions. Supabase stores extracted email fields and searchable
text; MongoDB stores vectors, chat sessions/messages, and the latest daily
brief. Neither database stores the original email body.
