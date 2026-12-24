# HyperDesk

HyperDesk will read support emails, find the answer in a company's help docs and draft a reply with
sources. A person approves every reply before it is sent.

**Status:** step 2 of 7. You can log in, upload help docs and search them. Replies come next.

## Run it with Docker

1. Copy `.env.example` to `.env` and fill in the two values.
2. Start everything:

   ```
   docker compose up --build
   ```

3. In a second terminal, create the first user. It asks for a password.

   ```
   docker compose exec api python -m app.create_user --workspace "Acme" --email you@example.com --role admin
   ```

4. Open http://localhost:8000/docs and call `POST /auth/login`. Paste the token into **Authorize**.
5. Upload a few files from `backend/evals/docs` with `POST /documents`, then ask something with
   `GET /search`.

The first build takes a while, because it also downloads the embedding model (about 65 MB). The API restarts
by itself when you edit the code. `docker compose down` stops it and keeps the data.

## Run only the database in Docker

This is handy for a debugger. You need Python 3.13. These commands are for PowerShell.

1. Start the database with `docker compose up -d db`.
2. Create `backend/.env`, with the password from the main `.env` file:

   ```
   DATABASE_URL=postgresql+psycopg://hyperdesk:YOUR_PASSWORD@localhost:5433/hyperdesk
   JWT_SECRET=at-least-32-random-characters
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

A PostgreSQL that you installed yourself also works, if it has the pgvector extension and the database user is a
superuser.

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
embedding model to stay fast. The last command measures the real one.

```
docker compose exec api pytest
docker compose exec api ruff check .
docker compose exec api python -m evals.retrieval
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
    models.py       tables
    retrieval/      reading, splitting, embedding and searching documents
    security.py     passwords and login tokens
  evals/            sample help docs, questions and the quality check
  migrations/       database changes, in order
  tests/
docker-compose.yml
```
