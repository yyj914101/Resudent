# -*- coding: utf-8 -*-
"""utils/album_store.py — 零数据库迁移的模块级活动图片文件夹相册存储服务。

设计复用 WordFormStore 文件型持久化范式：
- 元数据：`DATA_DIR/albums/<module_key>/folders.json`（原子写 tmp → os.replace）
- 图片本体：`UPLOAD_FOLDER/attachments/<module_key>/albums/<folder_id>/<uuid4 hex>.<ext>`
- 安全护栏：module_key / folder_id / photo_id 严格正则白名单；仅放行图片后缀
  （png/jpg/jpeg/webp），单张上限 10MB；下载前 realpath 前缀强校验防路径穿越。
"""
import json
import os
import re
import uuid
from datetime import datetime
from typing import Dict, List, Optional, Tuple

_MODULE_KEY_RE = re.compile(r'^[a-z0-9_]{1,32}$')
_SAFE_ID_RE = re.compile(r'^[a-z]{2,4}_[0-9a-f]{8,24}$')
_ALLOWED_IMG_EXTS = {
    'png': 'image/png',
    'jpg': 'image/jpeg',
    'jpeg': 'image/jpeg',
    'webp': 'image/webp',
}
MAX_PHOTO_BYTES = 10 * 1024 * 1024


def _clean_name(raw: str, max_len: int = 120) -> str:
    s = (raw or '').replace('\\', '/').strip()
    s = ''.join(ch for ch in s if ord(ch) >= 32)
    return s[:max_len].strip()


class AlbumStore:
    """按活动名称分类建文件夹的图片相册存储。"""

    def __init__(self, data_root: str, upload_root: str, module_key: str):
        if not _MODULE_KEY_RE.match(module_key or ''):
            raise ValueError('非法模块标识')
        self.module_key = module_key
        self.meta_dir = os.path.abspath(os.path.join(data_root, 'albums', module_key))
        self.meta_path = os.path.join(self.meta_dir, 'folders.json')
        self.files_root = os.path.abspath(os.path.join(upload_root, 'attachments', module_key, 'albums'))
        os.makedirs(self.meta_dir, exist_ok=True)
        os.makedirs(self.files_root, exist_ok=True)

    def _load(self) -> Dict:
        if not os.path.isfile(self.meta_path):
            return {'folders': []}
        try:
            with open(self.meta_path, 'r', encoding='utf-8') as f:
                data = json.load(f)
            if isinstance(data, dict) and isinstance(data.get('folders'), list):
                return data
        except Exception:
            pass
        return {'folders': []}

    def _save(self, payload: Dict) -> None:
        tmp = self.meta_path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        os.replace(tmp, self.meta_path)

    def list_folders(self) -> List[Dict]:
        data = self._load()
        folders = data.get('folders', [])
        folders.sort(key=lambda x: x.get('updated_at', x.get('created_at', '')), reverse=True)
        return folders

    def create_folder(self, name: str, activity_date: str = '', created_by: str = '') -> Dict:
        clean = _clean_name(name, 100)
        if not clean:
            raise ValueError('请填写活动文件夹名称')
        data = self._load()
        for f in data['folders']:
            if f.get('name') == clean:
                raise ValueError(f'活动文件夹「{clean}」已存在')
        now = datetime.now().strftime('%Y-%m-%d %H:%M')
        folder = {
            'id': 'fl_' + uuid.uuid4().hex[:12],
            'name': clean,
            'activity_date': _clean_name(activity_date, 40),
            'created_by': created_by or '',
            'created_at': now,
            'updated_at': now,
            'photos': [],
        }
        data['folders'].insert(0, folder)
        self._save(data)
        return folder

    def rename_folder(self, folder_id: str, new_name: str, activity_date: Optional[str] = None) -> Dict:
        if not _SAFE_ID_RE.match(folder_id or ''):
            raise ValueError('非法的文件夹标识')
        clean = _clean_name(new_name, 100)
        if not clean:
            raise ValueError('文件夹名称不能为空')
        data = self._load()
        target = None
        for f in data['folders']:
            if f['id'] == folder_id:
                target = f
            elif f.get('name') == clean:
                raise ValueError(f'活动文件夹「{clean}」已存在')
        if target is None:
            raise ValueError('活动文件夹不存在')
        target['name'] = clean
        if activity_date is not None:
            target['activity_date'] = _clean_name(activity_date, 40)
        target['updated_at'] = datetime.now().strftime('%Y-%m-%d %H:%M')
        self._save(data)
        return target

    def delete_folder(self, folder_id: str) -> str:
        if not _SAFE_ID_RE.match(folder_id or ''):
            raise ValueError('非法的文件夹标识')
        data = self._load()
        kept = []
        removed = None
        for f in data['folders']:
            if f['id'] == folder_id:
                removed = f
            else:
                kept.append(f)
        if removed is None:
            raise ValueError('活动文件夹不存在')
        # 尽力清理磁盘照片文件
        fdir = os.path.realpath(os.path.join(self.files_root, folder_id))
        prefix = os.path.realpath(self.files_root) + os.sep
        if fdir.startswith(prefix) and os.path.isdir(fdir):
            for p in removed.get('photos', []):
                fp = os.path.realpath(os.path.join(fdir, p.get('stored_name', '')))
                if fp.startswith(fdir + os.sep) and os.path.isfile(fp):
                    try:
                        os.remove(fp)
                    except OSError:
                        pass
            try:
                os.rmdir(fdir)
            except OSError:
                pass
        data['folders'] = kept
        self._save(data)
        return removed['name']

    def add_photo(self, folder_id: str, filename: str, raw_bytes: bytes, uploaded_by: str = '') -> Dict:
        if not _SAFE_ID_RE.match(folder_id or ''):
            raise ValueError('非法的文件夹标识')
        orig = _clean_name(os.path.basename((filename or '').replace('\\', '/')), 180)
        if '.' not in orig:
            raise ValueError('仅支持 png / jpg / jpeg / webp 图片格式')
        ext = orig.rsplit('.', 1)[1].lower()
        if ext not in _ALLOWED_IMG_EXTS:
            raise ValueError('仅支持 png / jpg / jpeg / webp 图片格式')
        if not raw_bytes:
            raise ValueError('图片文件为空')
        if len(raw_bytes) > MAX_PHOTO_BYTES:
            raise ValueError('单张图片不能超过 10MB')

        data = self._load()
        target = next((f for f in data['folders'] if f['id'] == folder_id), None)
        if target is None:
            raise ValueError('目标活动文件夹不存在')

        fdir = os.path.realpath(os.path.join(self.files_root, folder_id))
        prefix = os.path.realpath(self.files_root) + os.sep
        if not fdir.startswith(prefix):
            raise ValueError('非法存储目录')
        os.makedirs(fdir, exist_ok=True)

        pid = 'ph_' + uuid.uuid4().hex[:12]
        stored = f'{uuid.uuid4().hex}.{ext}'
        abs_path = os.path.realpath(os.path.join(fdir, stored))
        if not abs_path.startswith(fdir + os.sep):
            raise ValueError('非法存储路径')
        with open(abs_path, 'wb') as fh:
            fh.write(raw_bytes)

        now = datetime.now().strftime('%Y-%m-%d %H:%M')
        photo = {
            'id': pid,
            'folder_id': folder_id,
            'original_name': orig,
            'stored_name': stored,
            'ext': ext,
            'mime': _ALLOWED_IMG_EXTS[ext],
            'size': len(raw_bytes),
            'uploaded_by': uploaded_by or '',
            'created_at': now,
        }
        target.setdefault('photos', []).insert(0, photo)
        target['updated_at'] = now
        self._save(data)
        return photo

    def resolve_photo(self, photo_id: str) -> Tuple[Dict, str]:
        if not _SAFE_ID_RE.match(photo_id or ''):
            raise ValueError('非法的图片标识')
        data = self._load()
        for f in data['folders']:
            for p in f.get('photos', []):
                if p.get('id') == photo_id:
                    fdir = os.path.realpath(os.path.join(self.files_root, f['id']))
                    abs_path = os.path.realpath(os.path.join(fdir, p.get('stored_name', '')))
                    prefix = os.path.realpath(self.files_root) + os.sep
                    if not abs_path.startswith(prefix) or not os.path.isfile(abs_path):
                        raise ValueError('图片文件不存在或已丢失')
                    return p, abs_path
        raise ValueError('图片记录不存在')

    def delete_photo(self, photo_id: str) -> str:
        if not _SAFE_ID_RE.match(photo_id or ''):
            raise ValueError('非法的图片标识')
        data = self._load()
        for f in data['folders']:
            photos = f.get('photos', [])
            for idx, p in enumerate(photos):
                if p.get('id') == photo_id:
                    fdir = os.path.realpath(os.path.join(self.files_root, f['id']))
                    abs_path = os.path.realpath(os.path.join(fdir, p.get('stored_name', '')))
                    prefix = os.path.realpath(self.files_root) + os.sep
                    if abs_path.startswith(prefix) and os.path.isfile(abs_path):
                        try:
                            os.remove(abs_path)
                        except OSError:
                            pass
                    removed_name = p.get('original_name', '')
                    photos.pop(idx)
                    f['updated_at'] = datetime.now().strftime('%Y-%m-%d %H:%M')
                    self._save(data)
                    return removed_name
        raise ValueError('图片记录不存在')
