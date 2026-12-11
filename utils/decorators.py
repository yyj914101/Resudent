from functools import wraps
from flask import session, redirect, url_for, jsonify, request
from models import User, Role
import json
from utils.permissions import user_has_permission

def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user_id' not in session:
            if request.is_json or request.headers.get('X-Requested-With') == 'XMLHttpRequest':
                return jsonify({'success': False, 'msg': '未登录'}), 401
            return redirect(url_for('auth.login'))
        return f(*args, **kwargs)
    return decorated_function

def admin_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user_id' not in session:
            return redirect(url_for('auth.login'))
        user = User.query.get(session['user_id'])
        if not user or user.role_id != 1:  # role_id=1 is super admin
            return jsonify({'success': False, 'msg': '权限不足'}), 403
        return f(*args, **kwargs)
    return decorated_function

def permission_required(perm_key):
    """Check if user has specific permission.
    perm_key format: 'module.action' e.g. 'resident.add'
    """
    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            if 'user_id' not in session:
                return redirect(url_for('auth.login'))
            user = User.query.get(session['user_id'])
            if not user:
                return redirect(url_for('auth.login'))
            # Super admin (role_id=1) has all permissions
            if user.role_id == 1:
                return f(*args, **kwargs)
            if not user_has_permission(user, perm_key):
                return jsonify({'success': False, 'msg': '权限不足'}), 403
            return f(*args, **kwargs)
        return decorated_function
    return decorator


def check_crypto_unlocked():
    """185A：检查加密密钥是否已解锁；未解锁时返回 (response, 423)，已解锁返回 None。"""
    from utils.crypto import key_holder
    if not key_holder.is_initialized:
        return jsonify({
            'success': False,
            'code': 'CRYPTO_LOCKED',
            'msg': '加密密钥未解锁，请先前往 /auth/unlock 输入启动口令解锁后再执行导入',
            'unlock_url': '/auth/unlock',
        }), 423
    return None


def require_crypto_unlocked(f):
    """185A：涉及加密落库的批量导入入口前置守卫，阻断未解锁状态下的空跑全败。"""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        locked = check_crypto_unlocked()
        if locked is not None:
            return locked
        return f(*args, **kwargs)
    return decorated_function


# ── 185：锁定态导入入口集中守卫 ──────────────────────────────────────────────
# 首轮生产实测 + 隔离实例锁定态逐端点探测：密钥未解锁时导入入口无一预检——
#   · 通用域批量引擎 8 个域（低保/医保/农保/残疾/特困/困境儿童/关爱/公益岗）回「已提交后台分批导入」，
#     后台整批失败，并把无证件号的残缺行写进业务表（低保 228 / 残疾 79 / 关爱 43 / 特困 752 行）；
#   · 7 个直导入口（垃圾桶/清洁工/应急值班/应急队伍/党员/党员发展/退休）未捕获 CryptoUninitialized 直接 500。
# 逐端点加装饰器易漏（185A 补丁只护住 6 个），改为按路由规则集中拦截：POST 且路径含 import/upload
# 的入口默认受管，仅下列登记过的入口放行。新增导入端点默认即受管；
# tests/test_185_import_hardening.py 在锁定态下逐端点断言 423，并校验本表无失效项。
CRYPTO_IMPORT_EXEMPT = {
    # 纯解析探测 / 预览（不落库）
    '/dibao/api/import/sheets': '只枚举工作表',
    '/disabled/api/import/sheets': '只枚举工作表',
    '/organization/api/import-roster/sheets': '只枚举工作表',
    '/notice/api/record/import': '只解析预览（回填公示记录），落库走保存接口',
    # 只解析不落库的上传步骤：锁定态放行，落库步骤按各自既有契约给可读业务错误
    '/dynatable/api/upload': '软表 V1 上传只解析；建表步骤自带密钥预检',
    '/dynatable/api/upload-v2': '软表 V2 上传只解析；建批步骤按 132 契约返回 400 可读错误',
    # 导入向导 / 方案的配置管理（不写业务数据）
    '/import/<batch_id>/mapping': '保存字段映射',
    '/import/<batch_id>/void': '作废批次',
    '/import/profiles': '导入方案配置',
    '/import/registry/<code>/approve': '导入方案审批',
    '/import/registry/<code>/reject': '导入方案审批',
    # 不涉加密的业务导入（隔离实例锁定态实测可正常完成）
    '/civilization/api/plans/import': '活动计划清单，无敏感字段',
    '/safety/api/emergency/supplies/import': '应急物资，无敏感字段',
    # 授权文件：激活流程可能先于首次解锁
    '/license/api/import': '授权文件导入',
    # 附件 / 文件类上传（非台账导入）
    '/care/api/attachments/upload': '附件',
    '/civilization/api/attachments/upload': '附件',
    '/civilization/api/albums/folders/<folder_id>/upload': '活动相册图片',
    '/civilization/api/conventions/upload-docx': '公约文档',
    '/disabled/api/attachments/upload': '附件',
    '/election/api/attachments/upload': '附件',
    '/safety/api/file/upload': '安全档案文件',
    '/subsidy/api/attachments/upload': '附件',
    '/visit/api/photo/upload': '走访照片',
    '/word-form/api/template/upload': 'Word 模板',
    '/backup/api/restore-upload': '备份恢复（独立于业务导入的运维入口）',
}


def crypto_import_guard_applies(rule: str) -> bool:
    """该路由规则是否受锁定态导入守卫管：POST + 路径含 import/upload，且未登记豁免。"""
    if 'import' not in rule and 'upload' not in rule:
        return False
    return rule not in CRYPTO_IMPORT_EXEMPT


def register_crypto_import_guard(app):
    """挂载锁定态导入守卫。须在全部蓝图注册之后、权限钩子之后调用：
    未登录 / 无权限 / CSRF 失败仍由各自钩子先判，守卫只对已登录用户的受管导入入口生效。"""
    from flask import g

    @app.before_request
    def enforce_crypto_unlocked_import():
        rule = request.url_rule
        if rule is None or request.method != 'POST':
            return None
        if not crypto_import_guard_applies(rule.rule):
            return None
        if g.get('current_user') is None or not getattr(g.current_user, 'is_active', False):
            return None
        return check_crypto_unlocked()

    return enforce_crypto_unlocked_import
