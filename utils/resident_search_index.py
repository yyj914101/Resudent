from collections import defaultdict
import hashlib
import hmac
import os
import re
import threading
import time
from datetime import datetime

from sqlalchemy import delete, event, func, insert, inspect as sa_inspect, or_, select
from sqlalchemy.orm import Session

from models import db
from models.resident import Resident
from models.resident_search_index import (
    ResidentSearchIndexState,
    ResidentSearchToken,
)
from utils.crypto import key_holder

MIN_FRAGMENT_LENGTH = 4
MAX_CANDIDATE_DECRYPTIONS = 500
_TOKEN_KEY_LABEL = b'shucun-resident-search-index-v1'
_TOKEN_FIELD_ID = 'id_card'
_TOKEN_FIELD_PHONE = 'phone'
_TOKEN_FIELD_MARKER = 'marker'

# Patch 236：索引重建与状态缓存参数
REBUILD_RESIDENT_BATCH = 1000       # 每批读取居民数（keyset 分页，避免长游标）
REBUILD_TOKEN_BATCH = 2000          # 每批 executemany 写入 token 数
STATUS_CACHE_TTL_SECONDS = 15.0     # 状态缓存 TTL（15s；写入/重建事件即时失效）

_STATUS_CACHE = {}                  # {(db_uri, fingerprint): (expires_monotonic, result_dict)}
_STATUS_CACHE_LOCK = threading.Lock()
_BUILD_GUARD = threading.Lock()     # 重建互斥（单进程串行）
_BUILD_STATE = {
    'building': False,
    'fingerprint': '',
    'started_at': 0.0,
    'finished_at': 0.0,
    'processed': 0,
    'total': 0,
    'error': '',
    'thread': None,
}


def _current_key():
    if not key_holder.is_initialized:
        return None
    return hmac.new(
        _TOKEN_KEY_LABEL,
        key_holder.get_key_bytes(),
        hashlib.sha256,
    ).digest()


def _key_fingerprint(key):
    return hmac.new(key, b'index-state-v1', hashlib.sha256).hexdigest()


def _normalize_id(value):
    return re.sub(r'\s+', '', str(value or '')).upper()


def _normalize_fragment(value):
    return re.sub(r'\s+', '', str(value or '')).upper()


def _window_tokens(value):
    normalized = _normalize_fragment(value)
    return {
        normalized[index:index + MIN_FRAGMENT_LENGTH]
        for index in range(0, len(normalized) - MIN_FRAGMENT_LENGTH + 1)
    }


def _id_tokens(value):
    return _window_tokens(_normalize_id(value))


def _phone_tokens(value):
    tokens = set()
    for run in re.findall(r'\d+', str(value or '')):
        tokens.update(_window_tokens(run))
    return tokens


def _token_hash(key, field, token):
    payload = ('%s\0%s' % (field, token)).encode('utf-8')
    return hmac.new(key, payload, hashlib.sha256).hexdigest()


def _decrypt_or_plain(resident, field):
    ciphertext = getattr(resident, '%s_enc' % field, None)
    if ciphertext and key_holder.is_initialized:
        try:
            value = key_holder.decrypt(ciphertext)
            if value:
                return value
        except Exception:
            pass
    return getattr(resident, field, None) or ''


def _build_tokens(resident, key, bind_resident=True):
    rows = []
    values = (
        (_TOKEN_FIELD_ID, _id_tokens(_decrypt_or_plain(resident, 'id_card'))),
        (_TOKEN_FIELD_PHONE, _phone_tokens(_decrypt_or_plain(resident, 'phone'))),
    )
    for field, tokens in values:
        for token in sorted(tokens):
            kwargs = {
                'field': field,
                'token_hash': _token_hash(key, field, token),
            }
            if bind_resident:
                kwargs['resident'] = resident
            else:
                kwargs['resident_id'] = resident.id
            rows.append(ResidentSearchToken(**kwargs))
    if not rows and any(
        getattr(resident, name, None) is not None
        for name in ('id_card', 'id_card_enc', 'phone', 'phone_enc')
    ):
        kwargs = {
            'field': _TOKEN_FIELD_MARKER,
            'token_hash': '',
        }
        if bind_resident:
            kwargs['resident'] = resident
        else:
            kwargs['resident_id'] = resident.id
        rows.append(ResidentSearchToken(**kwargs))
    return rows


def _pii_changed(resident):
    attrs = sa_inspect(resident).attrs
    return any(
        attrs[name].history.has_changes()
        for name in ('id_card', 'id_card_enc', 'phone', 'phone_enc')
    )


@event.listens_for(Session, 'before_flush')
def _maintain_resident_search_tokens(session, flush_context, instances):
    key = _current_key()
    if key is None:
        return
    new_residents = [
        obj for obj in session.new
        if isinstance(obj, Resident)
    ]
    changed_residents = [
        obj for obj in session.dirty
        if isinstance(obj, Resident) and _pii_changed(obj)
    ]
    if not new_residents and not changed_residents:
        return
    with session.no_autoflush:
        for resident in new_residents:
            resident.search_tokens = _build_tokens(resident, key)
        for resident in changed_residents:
            session.execute(
                delete(ResidentSearchToken).where(
                    ResidentSearchToken.resident_id == resident.id,
                )
            )
            for token in _build_tokens(resident, key, bind_resident=False):
                session.add(token)
            session.expire(resident, ['search_tokens'])


# Patch 236：任何可能影响索引完整性的 ORM flush / 批量删改都立即失效状态缓存
@event.listens_for(Session, 'after_flush')
def _invalidate_status_after_flush(session, flush_context):
    invalidate_search_index_status_cache()


@event.listens_for(Session, 'after_bulk_delete')
def _invalidate_status_after_bulk_delete(delete_context):
    invalidate_search_index_status_cache()


@event.listens_for(Session, 'after_bulk_update')
def _invalidate_status_after_bulk_update(update_context):
    invalidate_search_index_status_cache()


def _pii_filter():
    return or_(
        Resident.id_card.isnot(None),
        Resident.id_card_enc.isnot(None),
        Resident.phone.isnot(None),
        Resident.phone_enc.isnot(None),
    )


def _has_missing_index_entries():
    return db.session.query(Resident.id).filter(
        _pii_filter(),
        ~Resident.search_tokens.any(),
    ).first() is not None


def invalidate_search_index_status_cache():
    """清空进程内索引状态缓存（写入/删除/重建/解锁后调用）。"""
    with _STATUS_CACHE_LOCK:
        _STATUS_CACHE.clear()


def _status_cache_key(fingerprint):
    try:
        from flask import current_app
        uri = current_app.config.get('SQLALCHEMY_DATABASE_URI', '')
    except Exception:
        uri = ''
    return (uri, fingerprint)


def _building_snapshot(fingerprint):
    with _STATUS_CACHE_LOCK:
        if not _BUILD_STATE['building']:
            return None
        if _BUILD_STATE['fingerprint'] and _BUILD_STATE['fingerprint'] != fingerprint:
            return None
        return {
            'building': True,
            'processed': int(_BUILD_STATE['processed']),
            'total': int(_BUILD_STATE['total']),
        }


def _compute_search_index_status(fingerprint):
    state = db.session.get(ResidentSearchIndexState, 1)
    if state and state.complete and state.key_fingerprint == fingerprint:
        if not _has_missing_index_entries():
            return {'ready': True, 'reason': 'ready', 'message': ''}
        return {
            'ready': False,
            'reason': 'incomplete',
            'message': '身份证及手机号片段索引尚未就绪',
        }

    if state is None and not _has_missing_index_entries():
        return {'ready': True, 'reason': 'ready', 'message': ''}

    return {
        'ready': False,
        'reason': 'incomplete',
        'message': '身份证及手机号片段索引尚未就绪',
    }


def resident_search_index_status():
    key = _current_key()
    if key is None:
        return {
            'ready': False,
            'reason': 'locked',
            'message': '片段索引尚未就绪：加密密钥未解锁，身份证及手机号片段搜索暂不可用',
        }

    fingerprint = _key_fingerprint(key)
    # 后台重建进行中：直接返回 incomplete + building，不再做全表 NOT EXISTS 探测
    building = _building_snapshot(fingerprint)
    if building is not None:
        return {
            'ready': False,
            'reason': 'incomplete',
            'message': '身份证及手机号片段索引尚未就绪',
            'building': True,
            'progress': {'processed': building['processed'], 'total': building['total']},
        }

    cache_key = _status_cache_key(fingerprint)
    now = time.monotonic()
    with _STATUS_CACHE_LOCK:
        hit = _STATUS_CACHE.get(cache_key)
        if hit is not None and hit[0] > now:
            return dict(hit[1])

    result = _compute_search_index_status(fingerprint)
    with _STATUS_CACHE_LOCK:
        _STATUS_CACHE[cache_key] = (now + STATUS_CACHE_TTL_SECONDS, dict(result))
    return dict(result)


def _set_build_progress(processed, total):
    with _STATUS_CACHE_LOCK:
        _BUILD_STATE['processed'] = int(processed)
        _BUILD_STATE['total'] = int(total)


def _decrypt_raw_or_plain(ciphertext, plain):
    """与 `_decrypt_or_plain` 同口径：优先解密 _enc，失败/空则回落明文列。"""
    if ciphertext and key_holder.is_initialized:
        try:
            value = key_holder.decrypt(ciphertext)
            if value:
                return value
        except Exception:
            pass
    return plain or ''


def _build_rows_for_values(resident_id, id_value, phone_value, key, has_pii):
    """与 `_build_tokens` 同口径，但直接产出可 executemany 的 dict 列表（不建 ORM 对象）。"""
    rows = []
    values = (
        (_TOKEN_FIELD_ID, _id_tokens(id_value)),
        (_TOKEN_FIELD_PHONE, _phone_tokens(phone_value)),
    )
    for field, tokens in values:
        for token in sorted(tokens):
            rows.append({
                'resident_id': resident_id,
                'field': field,
                'token_hash': _token_hash(key, field, token),
            })
    if not rows and has_pii:
        rows.append({
            'resident_id': resident_id,
            'field': _TOKEN_FIELD_MARKER,
            'token_hash': '',
        })
    return rows


def rebuild_resident_search_index():
    """全量重建片段索引（Patch 236：keyset 分批读取 + 分批 Core executemany，单事务原子提交）。"""
    key = _current_key()
    if key is None:
        return {
            'ready': False,
            'reason': 'locked',
            'message': '片段索引尚未就绪：加密密钥未解锁，无法建立片段搜索索引',
            'indexed': 0,
            'tokens': 0,
        }

    with _BUILD_GUARD:
        try:
            db.session.query(ResidentSearchToken).delete(synchronize_session=False)
            db.session.flush()
            total = db.session.query(func.count(Resident.id)).filter(_pii_filter()).scalar() or 0
            _set_build_progress(0, total)
            indexed = 0
            token_rows = 0
            processed = 0
            last_id = 0
            token_table = ResidentSearchToken.__table__
            while True:
                batch_residents = db.session.execute(
                    select(
                        Resident.id, Resident.id_card, Resident.id_card_enc,
                        Resident.phone, Resident.phone_enc,
                    ).where(
                        _pii_filter(), Resident.id > last_id,
                    ).order_by(Resident.id.asc()).limit(REBUILD_RESIDENT_BATCH)
                ).all()
                if not batch_residents:
                    break
                token_batch = []
                for rid, id_plain, id_enc, phone_plain, phone_enc in batch_residents:
                    has_pii = any(v is not None for v in (id_plain, id_enc, phone_plain, phone_enc))
                    rows = _build_rows_for_values(
                        rid,
                        _decrypt_raw_or_plain(id_enc, id_plain),
                        _decrypt_raw_or_plain(phone_enc, phone_plain),
                        key, has_pii,
                    )
                    if rows:
                        indexed += 1
                        token_rows += len(rows)
                        token_batch.extend(rows)
                        if len(token_batch) >= REBUILD_TOKEN_BATCH:
                            db.session.execute(insert(token_table), token_batch)
                            token_batch = []
                if token_batch:
                    db.session.execute(insert(token_table), token_batch)
                last_id = batch_residents[-1][0]
                processed += len(batch_residents)
                _set_build_progress(processed, total)

            state = db.session.get(ResidentSearchIndexState, 1)
            if state is None:
                state = ResidentSearchIndexState(id=1)
                db.session.add(state)
            state.key_fingerprint = _key_fingerprint(key)
            state.complete = True
            state.indexed_count = indexed
            state.updated_at = datetime.now()
            db.session.commit()
            _set_build_progress(processed, total)
            invalidate_search_index_status_cache()
            return {
                'ready': True,
                'reason': 'ready',
                'message': '',
                'indexed': indexed,
                'tokens': token_rows,
            }
        except Exception:
            db.session.rollback()
            invalidate_search_index_status_cache()
            raise


def ensure_resident_search_index():
    status = resident_search_index_status()
    if status['ready'] or status['reason'] == 'locked':
        return status
    return rebuild_resident_search_index()


def _should_run_index_build_sync(app):
    """测试/显式开关下同步重建，避免后台线程跨 pytest 用例写库造成抖动。"""
    try:
        if app is not None and app.config.get('TESTING'):
            return True
    except Exception:
        pass
    if os.environ.get('PYTEST_CURRENT_TEST'):
        return True
    return os.environ.get('SHUCUN_SEARCH_INDEX_SYNC') == '1'


def _run_search_index_build(app):
    try:
        with app.app_context():
            rebuild_resident_search_index()
    except Exception:
        try:
            app.logger.exception('resident search index background rebuild failed')
        except Exception:
            pass
        with _STATUS_CACHE_LOCK:
            _BUILD_STATE['error'] = 'failed'
    finally:
        with _STATUS_CACHE_LOCK:
            _BUILD_STATE['building'] = False
            _BUILD_STATE['finished_at'] = time.time()
            _BUILD_STATE['processed'] = _BUILD_STATE['total']
        invalidate_search_index_status_cache()


def schedule_resident_search_index_build(app=None, background=None):
    """Patch 236：解锁后调用——索引未就绪时立即返回，后台线程重建。

    - 已就绪/密钥锁定：原样返回 status；
    - 生产环境（非 TESTING/pytest）：启动后台线程，立即返回（带 building 标记）；
    - 测试环境或 `background=False`：同步调用 optimize 后的 `rebuild_resident_search_index`；
    - `background=True` 可强制后台路径（测试用）。
    """
    status = resident_search_index_status()
    if status.get('ready') or status.get('reason') == 'locked':
        return status

    if app is None:
        try:
            from flask import current_app
            app = current_app._get_current_object()
        except Exception:
            app = None
    if background is None:
        background = not _should_run_index_build_sync(app)
    if not background:
        return ensure_resident_search_index()
    if app is None:
        raise RuntimeError('schedule_resident_search_index_build requires a Flask app')

    key = _current_key()
    fingerprint = _key_fingerprint(key) if key else ''
    with _STATUS_CACHE_LOCK:
        if _BUILD_STATE['building']:
            out = dict(status)
            out['building'] = True
            return out
        _BUILD_STATE.update({
            'building': True,
            'fingerprint': fingerprint,
            'started_at': time.time(),
            'finished_at': 0.0,
            'processed': 0,
            'total': 0,
            'error': '',
            'thread': None,
        })
    try:
        thread = threading.Thread(
            target=_run_search_index_build, args=(app,),
            daemon=True, name='resident-search-index-build',
        )
        with _STATUS_CACHE_LOCK:
            _BUILD_STATE['thread'] = thread
        thread.start()
    except Exception:
        with _STATUS_CACHE_LOCK:
            _BUILD_STATE['building'] = False
        raise
    out = dict(status)
    out['building'] = True
    return out


def wait_for_search_index_build(timeout=30.0):
    """等待后台重建结束（测试/运维脚本用）；返回是否已结束。"""
    deadline = time.monotonic() + max(0.1, float(timeout))
    with _STATUS_CACHE_LOCK:
        thread = _BUILD_STATE.get('thread')
        building = bool(_BUILD_STATE['building'])
    if building and thread is not None:
        thread.join(max(0.0, deadline - time.monotonic()))
        return not thread.is_alive()
    return True


def indexed_fragment_matching_ids(fragment):
    """Patch 241：返回与片段全部 4-gram 匹配的居民 id 集合（不截断、不排序、不解密）。

    返回 (candidates, status)：
      - candidates is None → 索引未就绪/密钥未解锁（调用方回退旧检索路径）；
      - 空集合 → 索引已就绪但无匹配。
    供居民列表/按户/导出敏感子串检索在 SQL 层收窄候选，随后仍由调用方解密二次核验。
    """
    status = resident_search_index_status()
    if not status.get('ready') or status.get('reason') == 'locked':
        return None, status

    query_tokens = sorted(_window_tokens(fragment))
    if not query_tokens:
        return set(), status

    key = _current_key()
    if key is None:
        return None, status
    token_pairs = []
    lookup = set()
    for token in query_tokens:
        pair = (
            _token_hash(key, _TOKEN_FIELD_ID, token),
            _token_hash(key, _TOKEN_FIELD_PHONE, token),
        )
        token_pairs.append(pair)
        lookup.update(pair)

    rows = db.session.query(
        ResidentSearchToken.token_hash,
        ResidentSearchToken.resident_id,
    ).filter(
        ResidentSearchToken.token_hash.in_(lookup),
    ).all()
    residents_by_token = defaultdict(set)
    for token_hash, resident_id in rows:
        residents_by_token[token_hash].add(resident_id)

    candidates = None
    for id_hash, phone_hash in token_pairs:
        matched = residents_by_token.get(id_hash, set()) | residents_by_token.get(phone_hash, set())
        candidates = matched if candidates is None else candidates & matched
        if not candidates:
            break
    return set(candidates or ()), status


def indexed_fragment_candidate_rows(fragment):
    """Patch 242: return ordered candidate ORM rows once (no id list + second query)."""
    candidates, status = indexed_fragment_matching_ids(fragment)
    if candidates is None or not candidates:
        return [], status
    ordered = Resident.query.filter(
        Resident.id.in_(candidates),
    ).order_by(
        db.case((Resident.status.in_(('deceased', '\u6b7b\u4ea1')), 1), else_=0),
        Resident.id.asc(),
    ).limit(MAX_CANDIDATE_DECRYPTIONS).all()
    return ordered, status


def indexed_fragment_candidates(fragment):
    rows, status = indexed_fragment_candidate_rows(fragment)
    return [r.id for r in rows], status
