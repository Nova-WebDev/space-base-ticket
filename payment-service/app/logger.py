import logging
import sys

from app.settings import settings

logger = logging.getLogger("payment-service")
logger.setLevel(settings.log_level)

console_handler = logging.StreamHandler(sys.stdout)
console_handler.setLevel(settings.log_level)
console_handler.setFormatter(logging.Formatter("%(asctime)s - %(levelname)s - %(name)s - %(message)s"))

logger.addHandler(console_handler)
logger.propagate = False
