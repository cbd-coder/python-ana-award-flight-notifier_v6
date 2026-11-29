"""共通ログ。認証情報や画面内容をログに出さない。"""
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import traceback

LOG_DIR = Path(__file__).resolve().parent / "logs"
LOG_DIR.mkdir(exist_ok=True)

class SafeFormatter(logging.Formatter):
    def formatException(self, exc_info):
        # 例外本文やソース行には認証情報が含まれる可能性がある。
        kind, _, tb = exc_info
        frames = traceback.extract_tb(tb)
        return "\n".join(["Traceback (locations only):"] + [
            f"  {Path(f.filename).name}:{f.lineno} in {f.name}" for f in frames
        ] + [kind.__name__])

logger = logging.getLogger("ANA")
logger.setLevel(logging.INFO)
logger.propagate = False
if not logger.handlers:
    handler = RotatingFileHandler(LOG_DIR / "ana_search.log", maxBytes=2_000_000,
                                  backupCount=3, encoding="utf-8")
    handler.setFormatter(SafeFormatter("%(asctime)s [%(levelname)s] %(module)s:%(lineno)d %(message)s"))
    logger.addHandler(handler)
