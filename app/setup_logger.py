import logging, os
from logging.handlers import RotatingFileHandler

def setup_logger(name: str, get_handler: bool = True, file_handler: bool = True):
    logger = logging.getLogger(name)
    logger.setLevel(logging.DEBUG)

    formatter = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    if get_handler and not any(type(handler) is logging.StreamHandler for handler in logger.handlers):
        formatter = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
        handler = logging.StreamHandler()
        handler.setFormatter(formatter)
        logger.addHandler(handler)

    log_dir = "log"
    if not os.path.exists(log_dir):
        os.makedirs(log_dir)
    
    if file_handler and not any(isinstance(handler, RotatingFileHandler) for handler in logger.handlers):
        file_handler = RotatingFileHandler(
            f"{log_dir}/{name}.log", maxBytes=10 * 1024 * 1024,
            backupCount=5, encoding="utf-8",
        )
        formatter = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)
        
    return logger
