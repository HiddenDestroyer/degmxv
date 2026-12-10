# free signals: https://194-242-56-10.sslip.io/m/gh
"""trials table (every backtest variant, for the Deflated Sharpe Ratio)

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-24
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

import app.database.models

revision: str = "0002"
down_revision: Union[str, None] = "0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "trials",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("created_at", app.database.models.UTCDateTime(), nullable=False),
        sa.Column("trial_key", sa.String(length=16), nullable=False),
        sa.Column("strategy", sa.String(length=32), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("backtest_run_id", sa.Integer(), nullable=True),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date(), nullable=False),
        sa.Column("n_trades", sa.Integer(), nullable=False),
        sa.Column("sharpe_per_trade", sa.Float(), nullable=True),
        sa.Column("net_pnl", sa.Float(), nullable=False),
        sa.ForeignKeyConstraint(["backtest_run_id"], ["backtest_runs.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("trials", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_trials_trial_key"), ["trial_key"], unique=False)
    _backfill()


def _backfill() -> None:
    """Log every backtest already run, so N counts past variants too."""
    import json

    from app.backtesting.validation import moments, trial_key

    bind = op.get_bind()
    rows = bind.execute(sa.text("SELECT id, created_at, strategy, symbols, start_date, end_date, params, trades "
                                "FROM backtest_runs WHERE status = 'DONE' ORDER BY id")).fetchall()
    for r in rows:
        params = json.loads(r.params) if isinstance(r.params, str) else (r.params or {})
        symbols = json.loads(r.symbols) if isinstance(r.symbols, str) else (r.symbols or [])
        trades = json.loads(r.trades) if isinstance(r.trades, str) else (r.trades or [])
        m = moments([t.get("return_pct") for t in trades])
        bind.execute(sa.text(
            "INSERT INTO trials (created_at, trial_key, strategy, source, backtest_run_id, start_date, end_date, "
            "n_trades, sharpe_per_trade, net_pnl) VALUES (:c, :k, :s, 'backtest', :b, :sd, :ed, :n, :sr, :pnl)"),
            {"c": r.created_at, "k": trial_key(r.strategy, params, symbols), "s": r.strategy, "b": r.id,
             "sd": r.start_date, "ed": r.end_date, "n": len(trades), "sr": m["sr"] if m else None,
             "pnl": sum(t.get("net_pnl") or 0 for t in trades)})


def downgrade() -> None:
    with op.batch_alter_table("trials", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_trials_trial_key"))
    op.drop_table("trials")
