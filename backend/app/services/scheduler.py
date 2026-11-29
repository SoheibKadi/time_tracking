"""Weekly auto-invoice scheduler.

Runs every Monday at 00:05 UTC and creates draft invoices for every active
contract that has auto_invoice=True, covering the previous Mon 00:00 – Sun 23:59 UTC.
Skips the period if an invoice already exists or there are no billable hours.
"""
import logging
from datetime import date, timedelta
from decimal import Decimal

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from app.database import SessionLocal
from app.models import (
    Contract, ContractStatus, WorkSession, TimeWindow, WindowStatus,
    FreelancerProfile, Invoice, InvoiceLineItem,
)

logger = logging.getLogger(__name__)

_scheduler = AsyncIOScheduler(timezone="UTC")


def start() -> None:
    _scheduler.add_job(
        _create_weekly_invoices,
        CronTrigger(day_of_week="mon", hour=0, minute=5, timezone="UTC"),
        id="weekly_invoices",
        replace_existing=True,
    )
    _scheduler.start()
    logger.info("Auto-invoice scheduler started (fires every Monday 00:05 UTC)")


def stop() -> None:
    _scheduler.shutdown(wait=False)


def _create_weekly_invoices() -> None:
    """Create draft invoices for the Mon-Sun week that just ended."""
    today = date.today()          # It's Monday
    week_end = today - timedelta(days=1)    # Last Sunday
    week_start = week_end - timedelta(days=6)  # Last Monday

    db = SessionLocal()
    try:
        contracts = (
            db.query(Contract)
            .filter(Contract.status == ContractStatus.active, Contract.auto_invoice.is_(True))
            .all()
        )

        created = 0
        for contract in contracts:
            # Skip if an invoice already covers this exact period
            existing = db.query(Invoice).filter(
                Invoice.contract_id == contract.id,
                Invoice.period_start == week_start,
                Invoice.period_end == week_end,
            ).first()
            if existing:
                continue

            windows = (
                db.query(TimeWindow)
                .join(WorkSession)
                .filter(
                    WorkSession.contract_id == contract.id,
                    TimeWindow.started_at >= week_start,
                    TimeWindow.ended_at < week_end + timedelta(days=1),
                    TimeWindow.status.notin_([WindowStatus.deleted, WindowStatus.accepted_dispute]),
                )
                .all()
            )
            if not windows:
                continue

            total_secs = sum((w.ended_at - w.started_at).total_seconds() for w in windows)
            total_hours = Decimal(str(round(total_secs / 3600, 2)))
            subtotal = (total_hours * contract.hourly_rate).quantize(Decimal("0.01"))

            profile = db.query(FreelancerProfile).filter(
                FreelancerProfile.user_id == contract.worker_id
            ).first()
            prefix = profile.invoice_prefix if profile else "INV"
            num = profile.next_invoice_number if profile else 1
            invoice_number = f"{prefix}-{num:04d}"
            if profile:
                profile.next_invoice_number = num + 1

            description = (
                f"Week {week_start.strftime('%b %d')} – {week_end.strftime('%b %d, %Y')}"
                f" — {total_hours} hrs @ ${contract.hourly_rate}/hr"
            )

            invoice = Invoice(
                contract_id=contract.id,
                invoice_number=invoice_number,
                period_start=week_start,
                period_end=week_end,
                total_hours=total_hours,
                hourly_rate=contract.hourly_rate,
                subtotal=subtotal,
                tax_rate=Decimal("0"),
                tax_amount=Decimal("0"),
                total=subtotal,
            )
            db.add(invoice)
            db.flush()
            db.add(InvoiceLineItem(
                invoice_id=invoice.id,
                description=description,
                hours=total_hours,
                rate=contract.hourly_rate,
                amount=subtotal,
            ))
            created += 1

        db.commit()
        if created:
            logger.info("Auto-invoice: created %d invoice(s) for week %s – %s", created, week_start, week_end)
    except Exception:
        db.rollback()
        logger.exception("Auto-invoice generation failed")
    finally:
        db.close()
