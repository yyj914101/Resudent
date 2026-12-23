# -*- coding: utf-8 -*-
"""WSGI gzip middleware (Patch 245): compress text/static/JSON responses when client accepts gzip.

Pure standard library, no build chain. Skips HEAD, empty/small bodies, existing Content-Encoding,
non-200 status, and non-compressible MIME types. Preserves existing Vary tokens.
"""
import gzip

_COMPRESSIBLE_PREFIXES = (
    'text/html',
    'text/css',
    'text/plain',
    'text/javascript',
    'application/javascript',
    'application/x-javascript',
    'application/json',
    'image/svg+xml',
)


class GzipMiddleware:
    def __init__(self, app, min_size=1024, level=6):
        self.app = app
        self.min_size = int(min_size)
        self.level = int(level)

    def __call__(self, environ, start_response):
        method = (environ.get('REQUEST_METHOD') or 'GET').upper()
        accept = (environ.get('HTTP_ACCEPT_ENCODING') or '').lower()
        if method == 'HEAD' or 'gzip' not in accept or 'gzip;q=0' in accept:
            return self.app(environ, start_response)

        state = {'status': '200 OK', 'headers': [], 'writes': []}

        def capture_start(status, headers, exc_info=None):
            state['status'] = status
            state['headers'] = list(headers)
            def write(data):
                if data:
                    state['writes'].append(data)
            return write

        body_iter = self.app(environ, capture_start)
        try:
            body = b''.join(state['writes']) + b''.join(body_iter)
        finally:
            close = getattr(body_iter, 'close', None)
            if close is not None:
                close()

        status = state['status']
        headers = state['headers']
        code = str(status).split(' ', 1)[0]
        ctype = ''
        for key, value in headers:
            if key.lower() == 'content-type':
                ctype = (value or '').lower()
                break
        has_encoding = any(k.lower() == 'content-encoding' for k, _ in headers)
        compressible = any(ctype.startswith(p) for p in _COMPRESSIBLE_PREFIXES)

        if (code in ('200', '201') and compressible and not has_encoding
                and len(body) >= self.min_size):
            compressed = gzip.compress(body, compresslevel=self.level, mtime=0)
            new_headers = []
            vary_values = []
            for key, value in headers:
                lk = key.lower()
                if lk in ('content-length', 'content-encoding'):
                    continue
                if lk == 'vary':
                    if value:
                        vary_values.extend(v.strip() for v in str(value).split(',') if v.strip())
                    continue
                new_headers.append((key, value))
            if 'Accept-Encoding' not in vary_values:
                vary_values.append('Accept-Encoding')
            new_headers.append(('Content-Encoding', 'gzip'))
            new_headers.append(('Content-Length', str(len(compressed))))
            new_headers.append(('Vary', ', '.join(dict.fromkeys(vary_values))))
            start_response(status, new_headers)
            return [compressed]

        start_response(status, headers)
        return [body]
