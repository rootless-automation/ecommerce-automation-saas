"""Protected channels: the mark, the copy choice, and a pickup's copy token (ADR-0013).

Revision ID: 0027
Revises: 0026
Create Date: 2026-12-20
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0027"
down_revision: str | None = "0026"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "listened_channels",
        sa.Column("protected", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    op.add_column(
        "listened_channels",
        sa.Column("copy_protected", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    op.add_column("listener_pickups", sa.Column("copy_token", sa.String(64), nullable=True))


def downgrade() -> None:
    op.drop_column("listener_pickups", "copy_token")
    op.drop_column("listened_channels", "copy_protected")
    op.drop_column("listened_channels", "protected")
