"""Logging da aplicação, separado dos logs das bibliotecas externas."""

import logging
import traceback
from logging.handlers import RotatingFileHandler
from pathlib import Path

LOGGER_NAME = 'music_bot'
LOG_DIRECTORY = Path(__file__).resolve().parents[1] / 'logs'


def configure_logging(directory=LOG_DIRECTORY, *, level=logging.INFO,
                      max_bytes=2 * 1024 * 1024, backup_count=3):
    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(level)
    logger.propagate = False

    # Evita handlers duplicados se a configuração for executada novamente.
    for handler in logger.handlers[:]:
        logger.removeHandler(handler)
        handler.close()

    formatter = logging.Formatter(
        '%(asctime)s [%(levelname)s] %(name)s | %(message)s',
        datefmt='%Y-%m-%d %H:%M:%S'
    )
    console = logging.StreamHandler()
    console.setFormatter(formatter)
    logger.addHandler(console)

    try:
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(
            directory / 'dj_cativeiro.log',
            maxBytes=max_bytes,
            backupCount=backup_count,
            encoding='utf-8'
        )
    except OSError as error:
        logger.warning('Logs em arquivo indisponíveis (%s); usando terminal.',
                       type(error).__name__)
    else:
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)

    return logger


def log_failure(logger, event, error):
    """Registra tipo e locais da falha sem incluir a mensagem da exceção."""
    original = getattr(error, 'original', error)
    if not isinstance(original, BaseException):
        original = error
    frames = traceback.extract_tb(original.__traceback__)
    location = ' > '.join(
        f'{Path(frame.filename).name}:{frame.lineno}:{frame.name}'
        for frame in frames[-8:]
    ) or 'sem traceback'
    logger.error('%s | tipo=%s | origem=%s',
                 event, type(original).__name__, location)
