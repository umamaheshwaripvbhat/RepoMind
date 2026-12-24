"""Enable pgvector and pgcrypto PostgreSQL extensions.

Why this is migration 0001:
- `vector` (pgvector) lets PostgreSQL store and index 384-dim code embeddings using HNSW.
- `pgcrypto` provides `gen_random_uuid()` for UUIDv4 primary keys starting in Stage 1.

Revision ID: 0001_enable_pgvector
Revises:
Create Date: 2026-12-23 22:05:00.000000
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0001_enable_pgvector"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.execute("CREATE EXTENSION IF NOT EXISTS pgcrypto")


def downgrade() -> None:
    op.execute("DROP EXTENSION IF EXISTS vector")
    op.execute("DROP EXTENSION IF EXISTS pgcrypto")
