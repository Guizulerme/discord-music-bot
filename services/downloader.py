import asyncio
import logging
import os
import sys
from pathlib import Path

from config import DOWNLOAD_MAX_SIZE, DOWNLOAD_TIMEOUT

logger = logging.getLogger('music_bot.downloader')

# Resolve executáveis, diretórios temporários, certificados e locale.
DOWNLOAD_ENV_KEYS = {
    'PATH', 'PATHEXT', 'SYSTEMROOT', 'WINDIR', 'COMSPEC',
    'HOME', 'USERPROFILE', 'APPDATA', 'LOCALAPPDATA', 'XDG_CACHE_HOME',
    'TEMP', 'TMP', 'TMPDIR', 'LANG', 'LC_ALL', 'LC_CTYPE',
    'SSL_CERT_FILE', 'SSL_CERT_DIR',
}

async def download_audio(track, directory):

    if not track.url:
        raise ValueError('Link original indisponível.')

    destination = str(
        Path(directory) / 'audio.%(ext)s'
    )

    spawn = asyncio.create_task(asyncio.create_subprocess_exec(
        sys.executable,
        '-m',
        'yt_dlp',
        '--ignore-config',
        '--no-playlist',
        '--no-progress',
        '--no-simulate',
        '--encoding',
        'utf-8',
        '-f',
        'bestaudio',
        '--max-filesize',
        DOWNLOAD_MAX_SIZE,
        '--print',
        'after_move:filepath',
        '-o',
        destination,
        '--',
        track.url,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env={key: value for key, value in os.environ.items() if key.upper() in DOWNLOAD_ENV_KEYS},
    ))

    # Protege a criação do processo para conseguir encerrá-lo se houver skip.
    try:
        process = await asyncio.shield(spawn)
    except asyncio.CancelledError:
        process = await spawn
        if process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
        await process.communicate()
        raise

    communication = asyncio.create_task(process.communicate())
    try:
        stdout, stderr = await asyncio.wait_for(
            asyncio.shield(communication), timeout=DOWNLOAD_TIMEOUT
        )
    except (asyncio.CancelledError, TimeoutError):
        if process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
        await communication
        raise

    if process.returncode != 0:

        raise RuntimeError(
            f'Download falhou: código '
            f'{process.returncode}'
        )

    paths = stdout.decode(
        'utf-8',
        errors='replace'
    ).strip().splitlines()

    if not paths:
        raise RuntimeError(
            'Nenhum arquivo foi baixado.'
        )

    file = Path(paths[-1]).resolve()

    if (
        not file.is_file()
        or file.parent != Path(directory).resolve()
    ):
        raise RuntimeError(
            'Arquivo de áudio inválido.'
        )

    logger.info('Áudio temporário preparado.')

    return str(file)
