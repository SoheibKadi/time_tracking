import io
from pathlib import Path
from jinja2 import Environment, FileSystemLoader

_template_dir = Path(__file__).parent.parent / "templates"
_jinja_env = Environment(loader=FileSystemLoader(str(_template_dir)))


def render_invoice_pdf(context: dict) -> bytes:
    """Render the invoice Jinja2 template to PDF bytes."""
    from weasyprint import HTML  # lazy import — not needed until called
    template = _jinja_env.get_template("invoice.html")
    html_str = template.render(**context)
    buf = io.BytesIO()
    # uncompressed_pdf=True avoids a WeasyPrint 62.x zopfli compression bug
    # ("'super' object has no attribute 'transform'"); file size is negligible.
    HTML(string=html_str).write_pdf(buf, uncompressed_pdf=True)
    return buf.getvalue()
