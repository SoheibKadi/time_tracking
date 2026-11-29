"""Suite 7 — Invoicing (10 tests)."""
import io
import uuid
from datetime import date, datetime, timezone, timedelta
from unittest.mock import MagicMock

import pytest

from tests.backend.conftest import make_window_in_db
from app.models import WindowStatus


def _create_invoice(client, contract_id, headers, **kwargs):
    today = date.today()
    payload = {
        "contract_id": contract_id,
        "period_start": str(date(today.year, today.month, 1)),
        "period_end": str(today),
        "tax_rate": "0",
        **kwargs,
    }
    return client.post("/v1/invoices", headers=headers, json=payload)


def test_create_invoice_calculates_hours(client, contract, session_obj, worker_headers, db):
    # 2 non-excluded windows of 10 min each = ~0.33 hrs
    make_window_in_db(db, session_obj["id"])
    make_window_in_db(db, session_obj["id"])
    resp = _create_invoice(client, contract["id"], worker_headers)
    assert resp.status_code == 201
    body = resp.json()
    assert float(body["total_hours"]) > 0
    assert float(body["subtotal"]) > 0
    assert len(body["line_items"]) == 1


def test_invoice_excludes_deleted_windows(client, contract, session_obj, worker_headers, db):
    make_window_in_db(db, session_obj["id"], status=WindowStatus.deleted)
    resp = _create_invoice(client, contract["id"], worker_headers)
    assert resp.status_code == 201
    assert float(resp.json()["total_hours"]) == 0.0


def test_invoice_excludes_accepted_disputes(client, contract, session_obj, worker_headers, db):
    make_window_in_db(db, session_obj["id"], status=WindowStatus.accepted_dispute)
    resp = _create_invoice(client, contract["id"], worker_headers)
    assert float(resp.json()["total_hours"]) == 0.0


def test_invoice_includes_rejected_disputes(client, contract, session_obj, worker_headers, db):
    make_window_in_db(db, session_obj["id"], status=WindowStatus.rejected_dispute)
    resp = _create_invoice(client, contract["id"], worker_headers)
    assert float(resp.json()["total_hours"]) > 0.0


def test_invoice_number_increments(client, contract, worker_headers):
    r1 = _create_invoice(client, contract["id"], worker_headers)
    r2 = _create_invoice(client, contract["id"], worker_headers)
    assert r1.json()["invoice_number"] == "INV-0001"
    assert r2.json()["invoice_number"] == "INV-0002"


def test_invoice_tax_calculation(client, contract, session_obj, worker_headers, db):
    make_window_in_db(db, session_obj["id"])
    resp = _create_invoice(client, contract["id"], worker_headers, tax_rate="10")
    assert resp.status_code == 201
    body = resp.json()
    subtotal = float(body["subtotal"])
    tax = float(body["tax_amount"])
    total = float(body["total"])
    assert pytest.approx(tax, rel=1e-2) == subtotal * 0.10
    assert pytest.approx(total, rel=1e-2) == subtotal + tax


def test_invoice_zero_tax(client, contract, worker_headers):
    resp = _create_invoice(client, contract["id"], worker_headers, tax_rate="0")
    body = resp.json()
    assert float(body["tax_amount"]) == 0.0
    assert float(body["total"]) == float(body["subtotal"])


def test_update_invoice_status(client, contract, worker_headers):
    inv_id = _create_invoice(client, contract["id"], worker_headers).json()["id"]
    r1 = client.patch(f"/v1/invoices/{inv_id}", headers=worker_headers, json={"status": "sent"})
    assert r1.json()["status"] == "sent"
    r2 = client.patch(f"/v1/invoices/{inv_id}", headers=worker_headers, json={"status": "paid"})
    assert r2.json()["status"] == "paid"


def test_download_pdf(client, contract, worker_headers):
    inv_id = _create_invoice(client, contract["id"], worker_headers).json()["id"]
    resp = client.get(f"/v1/invoices/{inv_id}/pdf", headers=worker_headers)
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "application/pdf"
    assert resp.content.startswith(b"%PDF")


def test_invoice_wrong_owner(client, worker2, worker2_headers, contract, worker_headers):
    inv_id = _create_invoice(client, contract["id"], worker_headers).json()["id"]
    resp = client.get(f"/v1/invoices/{inv_id}/pdf", headers=worker2_headers)
    assert resp.status_code == 404


def test_pdf_render_passes_uncompressed_flag(mocker):
    """Regression: WeasyPrint 62.x raises AttributeError in its zopfli
    compression path ('super' has no attribute 'transform'). The fix is
    to always call write_pdf(buf, uncompressed_pdf=True).

    Before fix: write_pdf(buf) — no uncompressed_pdf argument.
    After fix:  write_pdf(buf, uncompressed_pdf=True).
    """
    write_pdf_kwargs = {}

    class _FakeDoc:
        def write_pdf(self, buf, **kwargs):
            write_pdf_kwargs.update(kwargs)
            buf.write(b"%PDF-1.4 test")

    mocker.patch("weasyprint.HTML", return_value=_FakeDoc())
    mocker.patch(
        "app.services.pdf._jinja_env.get_template",
        return_value=MagicMock(render=lambda **kw: "<html><body>Test</body></html>"),
    )

    from app.services.pdf import render_invoice_pdf
    result = render_invoice_pdf({})

    assert result.startswith(b"%PDF"), "Should produce PDF bytes"
    assert write_pdf_kwargs.get("uncompressed_pdf") is True, (
        "uncompressed_pdf=True must be passed to write_pdf to avoid "
        "WeasyPrint zopfli AttributeError on Python 3.12"
    )


def test_delete_invoice(client, contract, worker_headers):
    inv_id = _create_invoice(client, contract["id"], worker_headers).json()["id"]
    resp = client.delete(f"/v1/invoices/{inv_id}", headers=worker_headers)
    assert resp.status_code == 204
    # Confirm it's gone
    assert client.get("/v1/invoices", headers=worker_headers).json() == []


def test_delete_invoice_wrong_owner(client, contract, worker_headers, worker2_headers):
    inv_id = _create_invoice(client, contract["id"], worker_headers).json()["id"]
    resp = client.delete(f"/v1/invoices/{inv_id}", headers=worker2_headers)
    assert resp.status_code == 404


# ── Integration: real WeasyPrint rendering ────────────────────────────────────

def _weasyprint_works() -> bool:
    """Return True only when WeasyPrint can render a minimal page."""
    try:
        import io
        from weasyprint import HTML
        buf = io.BytesIO()
        HTML(string="<html><body>ok</body></html>").write_pdf(buf, uncompressed_pdf=True)
        return buf.getvalue()[:4] == b"%PDF"
    except Exception:
        return False


@pytest.mark.skipif(
    not _weasyprint_works(),
    reason="WeasyPrint requires GTK/Pango/Cairo (available in Docker, not bare Windows)",
)
def test_invoice_pdf_full_flow(client_real_pdf, db):
    """End-to-end: create invoice via API → download PDF → verify valid PDF returned.

    This test does NOT mock render_invoice_pdf so it exercises the actual
    WeasyPrint + pydyf rendering path.

    Root cause of the original bug: pydyf 0.11.0+ renamed Stream.transform
    → Stream.set_matrix; WeasyPrint 62.3 still calls super().transform(),
    raising AttributeError. Fix: pin pydyf==0.10.0 in requirements.txt.

    Important: this test must NOT use fixtures that pull in the `client`
    fixture (which mocks render_invoice_pdf). All setup is done inline here.
    """
    from tests.backend.conftest import _make_user, _login, make_window_in_db
    from app.models import Organization, FreelancerProfile

    # ── Set up a user + contract directly (no `client` fixture) ──────────────
    user = _make_user(db, "pdf_test@test.com", "PDF Tester")
    headers = _login(client_real_pdf, "pdf_test@test.com")

    contract_resp = client_real_pdf.post("/v1/contracts", headers=headers, json={
        "title": "PDF Test Contract",
        "hourly_rate": "50.00",
        "client": {"name": "PDF Client"},
    })
    assert contract_resp.status_code == 201
    contract_id = contract_resp.json()["id"]

    session_resp = client_real_pdf.post("/v1/sessions", headers=headers,
                                        json={"contract_id": contract_id})
    assert session_resp.status_code == 201
    session_id = session_resp.json()["id"]

    # Two 10-minute billable windows (~0.33 hrs)
    make_window_in_db(db, session_id)
    make_window_in_db(db, session_id)

    # ── Create invoice via POST (same as NewInvoice form does) ────────────────
    today = date.today()
    create_resp = client_real_pdf.post("/v1/invoices", headers=headers, json={
        "contract_id": contract_id,
        "period_start": str(date(today.year, today.month, 1)),
        "period_end": str(today),
        "tax_rate": "0",
    })
    assert create_resp.status_code == 201
    invoice_id = create_resp.json()["id"]

    # ── Download PDF — exercises the full WeasyPrint path ────────────────────
    pdf_resp = client_real_pdf.get(f"/v1/invoices/{invoice_id}/pdf", headers=headers)

    assert pdf_resp.status_code == 200, f"Expected 200: {pdf_resp.text}"
    assert pdf_resp.headers["content-type"] == "application/pdf"
    assert pdf_resp.content[:4] == b"%PDF", "Response must be a valid PDF"
    assert len(pdf_resp.content) > 1_000, (
        f"A real PDF should be at least 1 KB, got {len(pdf_resp.content)} bytes"
    )
