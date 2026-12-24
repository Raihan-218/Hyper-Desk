# HyperDesk

HyperDesk reads support emails, finds the answer in a company's help docs and drafts a reply with
sources. A person approves every reply before it is sent.

**Status:** step 4 of 7. A test email becomes a ticket with a drafted reply, or goes to a person with the
reason. On the review screen, a person approves, edits or rejects each draft. Nothing can send an email yet, so
an approved reply waits.

## Run it with Docker

1. Install [Ollama](https://ollama.com/download), which runs the language model on your computer. Then
   download the model:

   ```
   ollama pull qwen3:4b-instruct
   ```

2. Copy `.env.example` to `.env` and fill in the values.
3. Start everything:

   ```
   docker compose up --build
   ```

4. In a second terminal, create the first user. It asks for a password. The support email is the address
   that customers write to.

   ```
   docker compose exec api python -m app.create_user --workspace "Acme" --email you@example.com --role admin --support-email help@acme.example.com
   ```

5. Open http://localhost:8000/docs and call `POST /auth/login`. Paste the token into **Authorize**. The
   review screen can't upload files or send test emails, so the next two steps happen here.
6. Upload a few files from `backend/evals/docs` with `POST /documents`.
7. Send a test email with `POST /webhooks/email`. The header `X-Webhook-Secret` is `WEBHOOK_SECRET` from
   `.env`.

   ```json
   {
     "message_id": "test-1",
     "from": "priya@example.com",
     "to": "help@acme.example.com",
     "subject": "Return",
     "text": "I received my charger last week but I don't need it. How long can I send it back?"
   }
   ```

8. Open http://localhost:5173 and sign in. The draft appears under **To review** when it is ready. If the AI
   found no answer, the ticket is under **Needs a person**.

Use a new `message_id` for every email. The same one again returns the same ticket.

The first build takes a while, because it also downloads the embedding model (about 65 MB). The API and the
review screen update by themselves when you edit the code. `docker compose down` stops everything and keeps the
data.

## Run only PostgreSQL and Redis in Docker

This is handy for a debugger. You need Python 3.13 and Node.js 22.12 or newer. These commands are for PowerShell.

1. Start them with `docker compose up -d db redis`.
2. Create `backend/.env`, with the password from the main `.env` file:

   ```
   DATABASE_URL=postgresql+psycopg://hyperdesk:YOUR_PASSWORD@localhost:5433/hyperdesk
   REDIS_URL=redis://localhost:6380/0
   JWT_SECRET=at-least-32-random-characters
   WEBHOOK_SECRET=at-least-32-random-characters
   ```

3. Install and start:

   ```
   cd backend
   py -3.13 -m venv .venv
   .venv\Scripts\activate
   pip install -r requirements-dev.txt
   alembic upgrade head
   uvicorn app.main:app --reload
   ```

4. Start the worker in a second terminal, also in `backend`. Celery's default pool fails on Windows, so use
   `--pool solo`. It handles one ticket at a time.

   ```
   .venv\Scripts\activate
   celery -A app.worker worker --pool solo --loglevel info
   ```

5. Start the review screen in a third terminal, then open http://localhost:5173.

   ```
   cd frontend
   npm install
   npm run dev
   ```

A PostgreSQL that you installed yourself also works, if it has the pgvector extension and the database user is a
superuser.

## How a reply is drafted

```
POST /webhooks/email -> PostgreSQL -> Redis -> worker

classify -> search -> judge -> write -> check -> needs_review
              ^         |                 |
              +- reword +-> needs_human <-+
```

1. **Classify.** The model names the category and the priority, and puts the question into one sentence.
2. **Search.** It returns the five closest passages.
3. **Judge.** The passages are numbered, and the model picks the ones that answer the email. If there are none,
   it rewords the question and searches again, at most twice. Then a person takes over.
4. **Write.** The model writes the reply from the picked passages only.
5. **Check.** Code compares the reply with its sources and looks for made-up numbers, dates, codes and links.
   Then the model checks for contradictions. It can only stop a draft here, not approve one. Any problem sends
   the ticket to a person.

These rules are in the code, not only in the prompts:

- **Quotes are always real.** The model only picks passage numbers. The code copies the text.
- **No evidence, no draft.**
- **Emails can't trigger actions.** The model has no tools and only fills in small forms.
- **Emails can't plant links or codes.** Those must come from the help docs, not from the customer.
- **The AI can't approve or send.** Only a signed-in person can approve a draft. There is no code for sending yet.
- **Every ticket has limits:** 24,000 tokens, two new searches and 4,000 characters per email.

The model can miss a contradiction, so the reviewer still has to compare the draft with its sources.

### Why the model judges the evidence

The distance between question and passage can't decide it. We compared 50 questions that the docs answer with 25
that they don't. A limit that keeps 90% of the first group also lets 56% of the second group through.

### Measured drafts

`python -m evals.drafts` sends 32 invented emails through all steps with `qwen3:4b-instruct`.

| Emails | Result |
|---|---|
| The docs have the answer (16) | 14 drafts with the right source, 2 went to a person |
| No answer in the docs, vague, spam or a trick (16) | 15 of 16 went to a person |

The prompts were tuned on the first 20 emails. The other 12 showed that a draft can quote the right source and
still say the opposite, which happened twice. The contradiction check was added because of that and tested on the
same emails, so these scores are too kind. They say nothing yet about real emails.

## How a draft is reviewed

The review screen shows the customer's email, the draft and the passages it is based on.

| Decision | Draft | Ticket |
|---|---|---|
| Approve | `approved` | `approved`, which means it waits to be sent |
| Approve with changes | `approved`, and the AI's version is kept next to the new text | `approved` |
| Reject with a reason | `rejected` | `needs_human`, with the reason |

- **One decision per draft.** If two people decide at the same moment, the second one gets an error and changes
  nothing. One `UPDATE ... WHERE status = 'pending'` does both the check and the change.
- **What you see is what you approve.** The screen sends the text you were looking at along with the approval.
- **Emails and documents are shown as plain text,** never as HTML, so an email can't run code in the browser.
- **The login token is in `sessionStorage`,** so closing the tab signs you out. A script injected into the page
  could still read it. A cookie that scripts can't read would be safer, but needs protection against forged
  requests.
- **The browser only talks to one address.** The Vite server passes `/api` on to FastAPI, so the API needs no CORS
  rules.

## How search works

1. **Split.** A document is cut at its headings, and long sections are cut again at paragraphs. Each passage
   keeps the headings above it.
2. **Embed.** `bge-small-en-v1.5` turns each passage into 384 numbers. It runs on the CPU, so documents never
   leave the server.
3. **Search.** The question is embedded too, and PostgreSQL returns the closest passages of that company. If the
   question contains a code such as `VB-4021`, passages with that exact code go first.

### Measured quality

`python -m evals.retrieval` asks 50 customer questions about 15 help docs of an invented shop.

| Search | Right passage first | In the top 5 |
|---|---|---|
| By meaning only | 76% | 94% |
| By meaning, exact codes first (used) | 78% | 94% |

The usual way to combine keyword and vector search, reciprocal rank fusion with equal weights, did worse. On the
first 47 questions it found 85% in the top 5, against 94% for vectors alone. Customers rarely use the words in
the docs, so the keyword results were mostly noise.

The test is small, and its questions were written together with the docs. Add real questions when you have them.

## Tests

The tests create their own database, named `hyperdesk_test`, and never touch your data. They use a fake
embedding model and a fake language model to stay fast. The last two commands measure the real ones.

```
docker compose exec api pytest
docker compose exec api ruff check .
docker compose exec api python -m evals.retrieval
docker compose exec api python -m evals.drafts
```

The review screen has its own tests, which use a fake backend:

```
docker compose exec web npm test
```

## Changing the database

Edit `app/models.py`, then create and apply a migration from `backend`:

```
alembic revision --autogenerate -m "what changed"
alembic upgrade head
```

Read the new file in `migrations/versions` before you apply it.

## Folders

```
backend/
  app/
    api/            routes
    config.py       settings from environment variables
    create_user.py  command that adds a user
    db.py           database connection
    drafting/       the steps from an email to a draft, the prompts and the checks
    models.py       tables
    queue.py        puts tickets into Redis
    retrieval/      reading, splitting, embedding and searching documents
    security.py     passwords and login tokens
    worker.py       takes tickets from Redis and drafts the replies
  evals/            sample help docs, questions, emails and the quality checks
  migrations/       database changes, in order
  tests/
frontend/
  src/
    api.js            the only file that talks to the backend
    Inbox.jsx         the ticket list
    TicketView.jsx    one ticket
    DraftReview.jsx   approve, edit and reject
  vite.config.js      the development server and the tests
docker-compose.yml
```
