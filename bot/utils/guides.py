"""Private static manuals. Filenames are stable across releases."""
from pathlib import Path
import logging
from telegram import InputFile

log = logging.getLogger(__name__)
GUIDES_DIR = Path(__file__).resolve().parents[1] / "assets" / "guides"
GUIDE_NAMES = {role: f"RUTHLESS_PANDUAN_{role.upper()}.html" for role in (
    "member", "staff", "founder", "operator"
)}

def staff_guide_edition(*, operator: bool, native_status: str | None, full: bool = False) -> str | None:
    """Caller must already pass the live staff check; never expose the ops edition by role alone."""
    if full:
        return "operator" if operator else None
    if native_status == "creator":
        return "founder"
    if operator or native_status == "administrator":
        return "staff"
    return None

async def send_manual(bot, *, chat_id: int, actor_id: int, edition: str) -> bool:
    if chat_id != actor_id or edition not in GUIDE_NAMES:
        return False
    filename = GUIDE_NAMES[edition]
    try:
        path = GUIDES_DIR / filename
        with path.open("rb") as doc:
            await bot.send_document(
                chat_id=actor_id, document=InputFile(doc, filename=filename),
                caption="RUTHLESS · Field Manual. Unduh HTML, lalu buka dengan browser. Buku bisa dibaca offline."
            )
        return True
    except Exception:
        log.warning("Pengiriman buku panduan %s belum berhasil", edition)
        return False
