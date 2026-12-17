"""Tokenomics V2.1: 1 credit = 0.10 RUB (was 0.50 RUB). Every existing balance is multiplied by 5 so users keep their exact RUB value.

One-time data migration (take a database backup first). wallets.balance / paid_credits / bonus_credits / bonus_expiring_credits are
multiplied by 5; open (reserved, not yet settled) reservations and their job rows are scaled too, so a later capture / refund
stays in the new unit. A single audit row per wallet ('Пересчёт ×5') is written to the ledger so that wallets.balance keeps
matching the ledger sum (any pre-existing drift is preserved, not hidden).
"""
from alembic import op

revision = "0033_credit_scale_x5"
down_revision = "0032_message_reasoning"
branch_labels = None
depends_on = None


def upgrade():
    # 1. adjustment rows first: they need the OLD balance and the OLD open reservations of each wallet
    op.execute("""
        INSERT INTO ledger(user_id, amount, reason)
        SELECT w.user_id, 4 * (w.balance + COALESCE(r.held, 0)), 'Пересчёт баланса ×5 (1 монетка = 0,10 ₽)'
        FROM wallets w
        LEFT JOIN (SELECT user_id, SUM(-amount) AS held FROM ledger WHERE settle_state = 'reserved' AND amount < 0 GROUP BY user_id) r ON r.user_id = w.user_id
        WHERE w.balance + COALESCE(r.held, 0) > 0""")
    # 2. open reservations and their jobs keep their meaning in the new unit
    op.execute("UPDATE ledger SET amount = amount * 5 WHERE settle_state = 'reserved'")
    op.execute("UPDATE generation_jobs SET reserved_paid = reserved_paid * 5, reserved_bonus = reserved_bonus * 5, "
               "reserved_bonus_exp = reserved_bonus_exp * 5 "
               "WHERE status IN ('queued','running','reconciliation') AND charged_credits IS NULL AND NOT refunded")
    op.execute("UPDATE generation_jobs SET result = jsonb_set(result, '{final}', to_jsonb((result->>'final')::bigint * 5)) "
               "WHERE status IN ('queued','running','reconciliation') AND charged_credits IS NULL AND NOT refunded "
               "AND result IS NOT NULL AND result ? 'final' AND (result->>'final') ~ '^[0-9]+$'")
    # 3. the wallets themselves (the CHECK constraints balance = paid + bonus and expiring <= bonus hold after a uniform x5)
    op.execute("UPDATE wallets SET balance = balance * 5, paid_credits = paid_credits * 5, bonus_credits = bonus_credits * 5, "
               "bonus_expiring_credits = bonus_expiring_credits * 5 WHERE balance <> 0 OR paid_credits <> 0 OR bonus_credits <> 0")


def downgrade():
    raise RuntimeError("Downgrade is disabled; restore a verified backup instead")
