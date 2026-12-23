import hashlib
import json as _json

from flask import Blueprint, render_template, request, session
from models import db, DictCategory, DictItem
from utils.decorators import login_required
from utils.helpers import json_response, log_operation
from datetime import datetime

dict_bp = Blueprint('dict_mgmt', __name__)

# 仅服务端内部使用的 KV/偏好分类，不属于业务字典，不向页面或字典包下发。
_INTERNAL_DICT_CATEGORIES = ('系统设置', '用户界面偏好')


def _is_internal_dict_name(name):
    return str(name or '').strip() in _INTERNAL_DICT_CATEGORIES


def _is_internal_dict_category(category):
    return bool(category and _is_internal_dict_name(category.name))


def _parse_positive_form_id(field, required=False):
    """严格解析正整数 ID；返回 (value, error_message)。Patch 219 阻止畸形 id 绕过动作鉴权。"""
    raw = (request.form.get(field) or '').strip()
    if not raw:
        return (None, f'缺少{field}') if required else (None, None)
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return None, f'{field} 必须为正整数'
    if value <= 0:
        return None, f'{field} 必须为正整数'
    return value, None


@dict_bp.route('/')
@login_required
def list():
    """字典管理页：登录 + dict.view 可见（063-FIX，A 方案 §4.3）。

    登录由 @login_required 兜底；模块位由 BLUEPRINT_MODULES['dict_mgmt'] = 'dict' 判定。
    admin 专属已下沉到写操作端点（分类/项增删改仍 @admin_required），本页不放开任何写权限。
    """
    return render_template('dict_mgmt/list.html')


# ---- Dictionary Bundle（027 D3）----

def _build_dict_bundle():
    """全量字典：返回 (bundle, order)。

    - bundle = {分类名: {value: label}}（027 契约，原样保留——label() 与老消费方零改动）；
    - order  = {分类名: [{value, label}, ...]}（033 有序结构：按 sort_order 排序，
      下拉顺序唯一真源；jsonify 的 sort_keys 只重排对象 key，数组保持写入顺序，
      数字串 value 也不会被 JS 对象整形键重排）。
    仅启用项；分类不筛 is_active（与 get_dict_items 同口径）。
    """
    bundle = {}
    order = {}
    # R-048-02：`系统设置` 是 KV 配置分类（含大屏 token 等凭证），不得作为字典下发；
    # Patch 215：账号级引导状态同样存入内部偏好分类，字典包与管理列表均不暴露。
    cats = (DictCategory.query.filter(~DictCategory.name.in_(_INTERNAL_DICT_CATEGORIES))
            .order_by(DictCategory.sort_order.asc(), DictCategory.id.asc()).all())
    for cat in cats:
        pairs = {}
        ordered = []
        items = (DictItem.query.filter_by(category_id=cat.id, is_active=True)
                 .order_by(DictItem.sort_order.asc(), DictItem.id.asc()).all())
        for it in items:
            pairs[str(it.value)] = it.label
            ordered.append({'value': str(it.value), 'label': it.label})
        bundle[cat.name] = pairs
        order[cat.name] = ordered
    return bundle, order


def _dict_bundle_version(bundle, order):
    """内容哈希当版本号：任何保存/编辑/删除都会自发 bump（R4 版本失效，无需新表）。

    033：哈希输入含 bundle + order——order 形状/顺序一变版本同样失效，
    前端旧缓存（无 order 字段）不会与新形状混用。
    """
    payload = _json.dumps({'bundle': bundle, 'order': order}, ensure_ascii=False, sort_keys=True)
    return hashlib.md5(payload.encode('utf-8')).hexdigest()


@dict_bp.route('/api/bundle')
@login_required
def api_bundle():
    bundle, order = _build_dict_bundle()
    version = _dict_bundle_version(bundle, order)
    if request.args.get('v') == version:
        return json_response(True, data={'unchanged': True, 'v': version})
    return json_response(True, data={'unchanged': False, 'v': version,
                                     'bundle': bundle, 'order': order})


# ---- Categories ----

@dict_bp.route('/api/categories')
@login_required
def api_categories():
    categories = (DictCategory.query
                  .filter(~DictCategory.name.in_(_INTERNAL_DICT_CATEGORIES))
                  .order_by(DictCategory.sort_order.asc(), DictCategory.id.asc()).all())
    data = []
    for cat in categories:
        data.append({
            'id': cat.id,
            'name': cat.name,
            'description': cat.description or '',
            'is_active': cat.is_active,
            'sort_order': cat.sort_order or 0,
            'item_count': cat.items.count() if cat.items else 0,
            'created_at': cat.created_at.strftime('%Y-%m-%d %H:%M') if cat.created_at else '',
        })
    return json_response(True, data=data)


@dict_bp.route('/api/category/save', methods=['POST'])
@login_required
def api_category_save():
    item_id, id_error = _parse_positive_form_id('id')
    if id_error:
        return json_response(False, id_error), 400
    name = request.form.get('name', '').strip()
    description = request.form.get('description', '').strip()
    sort_order = request.form.get('sort_order', 0, type=int)

    if not name:
        return json_response(False, '分类名称不能为空')

    if item_id:
        cat = DictCategory.query.get(item_id)
        if not cat:
            return json_response(False, '分类不存在')
        if _is_internal_dict_category(cat):
            return json_response(False, '系统保留字典分类不允许通过字典管理接口修改'), 403
        if _is_internal_dict_name(name):
            return json_response(False, '系统保留分类名称不可用'), 403
        existing = DictCategory.query.filter(DictCategory.name == name, DictCategory.id != item_id).first()
        if existing:
            return json_response(False, '分类名称已存在')
        action = 'edit'
    else:
        if _is_internal_dict_name(name):
            return json_response(False, '系统保留分类名称不可用'), 403
        existing = DictCategory.query.filter_by(name=name).first()
        if existing:
            return json_response(False, '分类名称已存在')
        cat = DictCategory()
        action = 'add'

    cat.name = name
    cat.description = description
    cat.sort_order = sort_order

    db.session.add(cat)
    db.session.commit()
    log_operation(session.get('username'), '字典管理', action, f'{action}字典分类: {name}', result='success')
    return json_response(True, '保存成功')


@dict_bp.route('/api/category/delete/<int:cat_id>', methods=['POST'])
@login_required
def api_category_delete(cat_id):
    cat = DictCategory.query.get(cat_id)
    if not cat:
        return json_response(False, '分类不存在')
    if _is_internal_dict_category(cat):
        return json_response(False, '系统保留字典分类不允许删除'), 403
    name = cat.name
    # Items will be cascade-deleted (defined in model)
    db.session.delete(cat)
    db.session.commit()
    log_operation(session.get('username'), '字典管理', 'delete', f'删除字典分类: {name}', result='success')
    return json_response(True, '删除成功')


# ---- Items ----

@dict_bp.route('/api/items/<int:category_id>')
@login_required
def api_items(category_id):
    category = DictCategory.query.get(category_id)
    if _is_internal_dict_category(category):
        return json_response(False, '系统保留字典分类不允许通过字典管理接口访问'), 403
    items = DictItem.query.filter_by(category_id=category_id)\
        .order_by(DictItem.sort_order.asc(), DictItem.id.asc()).all()
    data = []
    for item in items:
        data.append({
            'id': item.id,
            'category_id': item.category_id,
            'label': item.label,
            'value': item.value,
            'sort_order': item.sort_order or 0,
            'is_active': item.is_active,
            'created_at': item.created_at.strftime('%Y-%m-%d %H:%M') if item.created_at else '',
        })
    return json_response(True, data=data)


@dict_bp.route('/api/item/save', methods=['POST'])
@login_required
def api_item_save():
    item_id, id_error = _parse_positive_form_id('id')
    if id_error:
        return json_response(False, id_error), 400
    category_id, category_id_error = _parse_positive_form_id('category_id', required=True)
    if category_id_error:
        return json_response(False, category_id_error), 400
    label = request.form.get('label', '').strip()
    value = request.form.get('value', '').strip()
    sort_order = request.form.get('sort_order', 0, type=int)

    category = DictCategory.query.get(category_id)
    if not category:
        return json_response(False, '分类不存在')
    if _is_internal_dict_category(category):
        return json_response(False, '系统保留字典分类不允许通过字典管理接口写入'), 403
    if not label:
        return json_response(False, '字典项名称不能为空')
    if not value:
        value = label

    if item_id:
        item = DictItem.query.get(item_id)
        if not item:
            return json_response(False, '字典项不存在')
        source_category = DictCategory.query.get(item.category_id)
        if _is_internal_dict_category(source_category):
            return json_response(False, '系统保留字典项不允许通过字典管理接口修改'), 403
        action = 'edit'
    else:
        item = DictItem()
        item.category_id = category_id
        action = 'add'

    item.label = label
    item.value = value
    item.sort_order = sort_order

    db.session.add(item)
    db.session.commit()
    log_operation(session.get('username'), '字典管理', action, f'{action}字典项: {label}', result='success')
    return json_response(True, '保存成功')


@dict_bp.route('/api/item/toggle/<int:item_id>', methods=['POST'])
@login_required
def api_item_toggle(item_id):
    item = DictItem.query.get(item_id)
    if not item:
        return json_response(False, '字典项不存在')
    if _is_internal_dict_category(DictCategory.query.get(item.category_id)):
        return json_response(False, '系统保留字典项不允许通过字典管理接口启停'), 403
    item.is_active = not item.is_active
    db.session.commit()
    status = '启用' if item.is_active else '停用'
    log_operation(session.get('username'), '字典管理', 'toggle', f'{status}字典项: {item.label}', result='success')
    return json_response(True, f'已{status}')


@dict_bp.route('/api/item/delete/<int:item_id>', methods=['POST'])
@login_required
def api_item_delete(item_id):
    item = DictItem.query.get(item_id)
    if not item:
        return json_response(False, '字典项不存在')
    if _is_internal_dict_category(DictCategory.query.get(item.category_id)):
        return json_response(False, '系统保留字典项不允许通过字典管理接口删除'), 403
    label = item.label
    db.session.delete(item)
    db.session.commit()
    log_operation(session.get('username'), '字典管理', 'delete', f'删除字典项: {label}', result='success')
    return json_response(True, '删除成功')
