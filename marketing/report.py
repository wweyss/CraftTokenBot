"""Cohort counts and CSV; financial data deliberately stays unavailable until billing integration."""
import csv
import io
from datetime import timedelta

from sqlalchemy import text

from .attribution import ACCOUNT_CTES
from .domain import aware_datetime

FIELDS = (
    "placement_id", "campaign_name", "platform_name", "utm_source",
    "new_registrations", "activated_users", "new_paying_users",
    "repeat_paying_users", "completed_topups",
)


def report_period(cohort_from, cohort_to, observed_to, coverage_from):
    """Separate acquisition period [from,to) from observation cutoff.

    coverage_from must be the operator-confirmed start of complete attributed
    account and successful-operation collection; no historical zeros invented.
    """
    if coverage_from is None:
        raise CoverageUnavailable("Сбор полной статистики ещё не подключён")
    start = aware_datetime(cohort_from)
    end = aware_datetime(cohort_to)
    cutoff = aware_datetime(observed_to)
    coverage = aware_datetime(coverage_from)
    if start < coverage:
        raise CoverageUnavailable("Период начинается до подключения полной статистики")
    if not start < end <= cutoff or cutoff - start > timedelta(days=366):
        raise ValueError("Период наблюдения: до 366 дней, окончание после периода привлечения")
    return dict(start=start, end=end, cutoff=cutoff)


class CoverageUnavailable(ValueError):
    pass


class MarketingReport:
    async def cohorts(self, conn, *, cohort_from, cohort_to, observed_to, coverage_from):
        args = report_period(cohort_from, cohort_to, observed_to, coverage_from)
        # Preaggregate per canonical user before joining campaign data: avoids
        # N*M multiplication between payment rows, jobs and account aliases.
        result = await conn.execute(text(f"""
            WITH RECURSIVE {ACCOUNT_CTES},
            acquired AS (
                SELECT a.canonical_id, a.registered_at, f.placement_id
                  FROM accounts a LEFT JOIN first_touches f USING (canonical_id)
                 WHERE a.registered_at>=:start AND a.registered_at<:end
            ),
            lifecycle AS (
                SELECT c.canonical_id,
                       count(*) FILTER (WHERE e.event_type='generation_completed') AS successful_generations,
                       count(*) FILTER (WHERE e.event_type='topup_completed') AS successful_topups
                  FROM acquired c JOIN account_map m USING (canonical_id)
                  JOIN marketing_events e ON e.user_id=m.original_id
                 WHERE e.occurred_at>=c.registered_at AND e.occurred_at<:cutoff
                   AND e.event_type IN ('generation_completed','topup_completed')
                 GROUP BY c.canonical_id
            )
            SELECT c.placement_id, mc.name AS campaign_name, p.platform_name, p.utm_source,
                   count(*) AS new_registrations,
                   count(*) FILTER (WHERE l.successful_generations>0) AS activated_users,
                   count(*) FILTER (WHERE l.successful_topups>0) AS new_paying_users,
                   count(*) FILTER (WHERE l.successful_topups>1) AS repeat_paying_users,
                   COALESCE(sum(l.successful_topups),0)::bigint AS completed_topups
              FROM acquired c LEFT JOIN lifecycle l USING (canonical_id)
              LEFT JOIN marketing_placements p ON p.id=c.placement_id
              LEFT JOIN marketing_campaigns mc ON mc.id=p.campaign_id
             GROUP BY c.placement_id, mc.name, p.platform_name, p.utm_source
             ORDER BY new_registrations DESC, c.placement_id NULLS LAST
        """), args)
        return [dict(row) for row in result.mappings()]


def safe_text_cell(value):
    """Prevent spreadsheet formula execution even with leading whitespace."""
    if value is None:
        return ""
    value = str(value)
    if value.lstrip().startswith(("=", "+", "-", "@")) or value.startswith(("\t", "\r", "\n")):
        return "'" + value
    return value


def cohort_csv(rows):
    out = io.StringIO(newline="")
    writer = csv.writer(out, delimiter=";", lineterminator="\r\n")
    writer.writerow(FIELDS)
    for row in rows:
        writer.writerow([safe_text_cell(row.get(field)) if field in FIELDS[:4]
                         else row.get(field, "") for field in FIELDS])
    return "\ufeff" + out.getvalue()
