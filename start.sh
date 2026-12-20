#!/bin/bash
set -e

# Convert Render's DATABASE_URL from postgresql:// to postgresql+asyncpg://
if [ -n "$DATABASE_URL" ]; then
    export DATABASE_URL="${DATABASE_URL/postgresql:\/\//postgresql+asyncpg:\/\/}"
fi

# Run migrations
alembic upgrade head

# Start the application
exec uvicorn app.main:app --host 0.0.0.0 --port $PORT --workers 1
