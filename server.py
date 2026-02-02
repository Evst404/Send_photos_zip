import argparse
import asyncio
import logging
import os
from pathlib import Path

from aiohttp import web
import aiofiles

logging.basicConfig(level=logging.DEBUG)
logger = logging.getLogger(__name__)
CHUNK_SIZE = 200 * 1024


async def archive(request):
    archive_hash = request.match_info['archive_hash']
    base_dir = request.app['photos_dir']
    delay = request.app['chunk_delay']
    archive_dir = (base_dir / archive_hash).resolve()
    if not archive_dir.is_dir() or os.path.commonpath([archive_dir, base_dir]) != str(base_dir):
        raise web.HTTPNotFound(text='Archive not found')

    response = web.StreamResponse(
        status=200,
        reason='OK',
        headers={
            'Content-Type': 'application/zip',
            'Content-Disposition': 'attachment; filename="photos.zip"',
        },
    )
    await response.prepare(request)

    proc = await asyncio.create_subprocess_exec(
        'zip',
        '-q',
        '-r',
        '-',
        '.',
        cwd=str(archive_dir),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )

    try:
        while True:
            chunk = await proc.stdout.read(CHUNK_SIZE)
            if not chunk:
                break
            logger.debug('Sending archive chunk ...')
            await response.write(chunk)
            if delay > 0:
                await asyncio.sleep(delay)
        await proc.wait()
        if proc.returncode != 0:
            stderr = await proc.stderr.read()
            raise RuntimeError(stderr.decode('utf-8', errors='replace').strip())
    except asyncio.CancelledError:
        logger.debug('Download was interrupted')
        raise
    except (ConnectionResetError, BrokenPipeError):
        logger.debug('Download was interrupted')
    finally:
        if proc.returncode is None:
            proc.terminate()
            try:
                await asyncio.shield(proc.communicate())
            except Exception as exc:
                proc.kill()
                await proc.communicate()
                if isinstance(exc, asyncio.CancelledError):
                    raise

    return response


async def handle_index_page(request):
    async with aiofiles.open('index.html', mode='r') as index_file:
        index_contents = await index_file.read()
    return web.Response(text=index_contents, content_type='text/html')


def main():
    parser = argparse.ArgumentParser(description='Async download service')
    parser.add_argument(
        '--photos-dir',
        default=os.getenv('PHOTOS_DIR', 'test_photos'),
        help='Path to directory with photo archives (env: PHOTOS_DIR)',
    )
    parser.add_argument(
        '--delay',
        type=float,
        default=float(os.getenv('CHUNK_DELAY', '0') or 0),
        help='Delay between chunks in seconds (env: CHUNK_DELAY)',
    )
    parser.add_argument(
        '--log',
        action='store_true',
        default=os.getenv('LOGGING', '1') == '1',
        help='Enable debug logging (env: LOGGING=1/0)',
    )
    parser.add_argument(
        '--no-log',
        action='store_true',
        help='Disable debug logging',
    )
    args = parser.parse_args()

    if args.no_log:
        logging.getLogger().setLevel(logging.WARNING)
    elif args.log:
        logging.getLogger().setLevel(logging.DEBUG)

    photos_dir = Path(args.photos_dir).expanduser().resolve()

    app = web.Application()
    app['photos_dir'] = photos_dir
    app['chunk_delay'] = max(args.delay, 0.0)
    app.add_routes([
        web.get('/', handle_index_page),
        web.get('/archive/{archive_hash}/', archive),
        web.get('/archive/{archive_hash}', archive),
    ])
    web.run_app(app)


if __name__ == '__main__':
    main()
