# Gmail email summarizer

The scraper is split into four small files:

- `src/agenticai_mailtracker/main.py`: Gmail fetching and command-line entry point
- `src/agenticai_mailtracker/database.py`: Supabase storage and duplicate handling
- `src/agenticai_mailtracker/llm.py`: structured email output and Groq setup
- `src/agenticai_mailtracker/prompts.py`: LLM system prompt
- `src/agenticai_mailtracker/rag.py`: local embeddings and MongoDB vector search
- `src/agenticai_mailtracker/chat.py`: chat sessions, history summaries, and tools
- `src/agenticai_mailtracker/web.py`: local Flask app and API
- `src/agenticai_mailtracker/templates/index.html`: email dashboard, scrape, and chat
- `src/agenticai_mailtracker/static/`: dashboard styles and browser behavior

It reads messages from Gmail's All Mail folder, summarizes and categorizes each
message with Groq, and saves the extracted information to Supabase. Raw email
bodies are not stored.

## Setup

Create a `.env` file in the project root:

```dotenv
SUPABASE_URL=your-supabase-project-url
SUPABASE_KEY=your-supabase-service-role-key
MAIL_USERNAME=your-gmail-address
MAIL_PASSWORD=your-gmail-app-password
MONGODB_URI=your-new-rotated-atlas-connection-string
GROQ_API_KEY=your-groq-api-key
GROQ_MODEL=your-groq-model-name
TAVILY_API_KEY=your-tavily-api-key
```

Use a Gmail app password if the account requires one. Keep the Supabase service
role key private; this script runs locally and uses that key to write to the
database. The script also accepts the existing misspelled `MAIl_PASSWORD`
variable, but `MAIL_PASSWORD` is preferred.

Before running the script, create the table in the Supabase SQL Editor:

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

The `email_summaries` table is required for scraping and the dashboard. The
`scrape_state` table is required for the scrape page to load and save progress.
Run the SQL above once in the Supabase SQL Editor. If the progress table is
missing, the scrape page reports that setup step directly.

`gmail_message_id` is the primary key. Repeated runs use an upsert that ignores
conflicts on that key, so a Gmail message cannot be inserted twice. The
`searchable_text` field combines the summary, sender, organization, details,
and dates for future semantic search.

## MongoDB RAG

The RAG code is in `src/agenticai_mailtracker/rag.py`. It uses FastEmbed with
`sentence-transformers/all-MiniLM-L6-v2` (384 dimensions) locally; the model is
downloaded on first use, and email text is not sent to an embedding service.
MongoDB stores one document per email in the `mailtracker.email_vectors`
collection. No email chunking is used. Each document keeps the extracted email
fields and uses the Gmail message ID as its unique MongoDB `_id`.

Run this once to create vectors for the emails already in Supabase. It is safe
to rerun: existing Gmail IDs are skipped.

```sh
uv run python src/agenticai_mailtracker/backfill_embeddings.py
```

Then create the vector index manually in MongoDB Atlas (see the
[MongoDB Vector Search index guide](https://www.mongodb.com/docs/vector-search/indexes/vector-search-type/)):

1. Open **Data Services → Database → Browse Collections** and select
   `mailtracker.email_vectors`.
2. Open **Search Indexes**, choose **Create Search Index**, select the
   **Vector Search** index type, and use the JSON editor.
3. Name the index `email_vector_index` and use this definition:

```json
{
  "fields": [
    {
      "type": "vector",
      "path": "embedding",
      "numDimensions": 384,
      "similarity": "cosine"
    },
    { "type": "filter", "path": "category" },
    { "type": "filter", "path": "sender_email" },
    { "type": "filter", "path": "organization" }
  ]
}
```

Wait until Atlas reports that the index is **Ready**. New emails processed by
`main.py` are saved to Supabase and then embedded into MongoDB. If embedding
fails after a Supabase insert, rerun the backfill script to fill in any missing
vectors.

Ask a question to retrieve the closest email summaries and have Groq answer
using those results:

```sh
uv run python src/agenticai_mailtracker/ask_emails.py "What interviews have been scheduled?"
```

The answer prints the retrieved email subjects and Gmail IDs as sources.
`MONGODB_URI` must be set in `.env`; do not commit the connection string. Since
the MongoDB credentials were shared in chat, rotate them and use the new URI
in your local `.env`.

## Chat assistant

Open **Chat assistant** in the local dashboard to start a conversation or select
an earlier one. Groq chooses whether a turn needs:

- `find_emails`: a direct Supabase query for simple category, sender,
  organization, and keyword filters
- `search_email_content`: semantic retrieval through the existing Atlas vector
  index, only when email meaning or content is needed
- `search_the_web`: Tavily results for current information or when web research
  is requested

Chat sessions and messages are stored in MongoDB in
`mailtracker.chat_sessions` and `mailtracker.chat_messages`. The app creates
these collections and indexes automatically; no additional Supabase SQL or
MongoDB collection setup is needed. When the active history grows beyond about
14,000 characters, older turns are summarized and saved to the chat session.
That summary and recent turns are used when you continue the conversation.
`GROQ_MODEL` must support tool calling. Semantic email search also requires the
existing Atlas `email_vector_index`. Chat replies render common Markdown
formatting, tables, and links safely in the browser.

Set `TAVILY_API_KEY` in `.env` to enable web search. Keep the key private; if it
has been exposed, revoke it and use a replacement.

## Last-24-hours brief

The dashboard opens on **Last 24 hours**. Select **Generate highlights** to
summarize the email summaries already stored in Supabase for the rolling 24-hour
UTC window. The report groups all matching messages under the six email
categories and includes overall highlights, actions/deadlines, and the saved
email summaries. Scrape first if you have not synced recent Gmail messages.
The latest generated report is saved in MongoDB as
`mailtracker.daily_briefs`; no extra SQL or manual collection setup is needed.

Install dependencies and run:

```sh
uv sync
uv run agenticai-mailtracker-web
```

Open `http://127.0.0.1:5000`. The dashboard fetches one page of 10 summaries at
a time from Supabase, sorted by received date; use **Load more** for the next
page. The scrape page defaults to the last saved scrape date. Before the first
UI scrape, it uses the newest email already in Supabase as the starting date
(or yesterday if the table is empty). The end date is always today. The saved
scrape timestamp and range are updated only after scraping, Supabase storage,
and MongoDB embedding all succeed. If the table was not created yet, run the
`scrape_state` SQL above once.

The command-line scraper remains available:

```sh
uv run python src/agenticai_mailtracker/main.py
```

By default, the script processes yesterday's emails. Pass ISO dates to fetch
another range; both dates are inclusive. If `--until` is omitted, it defaults
to today:

```sh
uv run python src/agenticai_mailtracker/main.py --since 2026-12-01 --until 2026-12-02
uv run python src/agenticai_mailtracker/main.py --since 2026-12-01
```

The installed `uv run agenticai-mailtracker` command remains available too.