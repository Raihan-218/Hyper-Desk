"""Start the API on a server: python -m app.server

One process updates the database and then answers requests. A free server is so slow that a
separate "alembic upgrade head" makes every start a third longer, and visitors wait for it.
"""

import os

import uvicorn
from alembic import command
from alembic.config import Config

from app.main import app

if __name__ == "__main__":
    # Without alembic.ini, because its log settings would replace ours.
    config = Config()
    config.set_main_option("script_location", "migrations")
    command.upgrade(config, "head")
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", 8000)), log_config=None)
