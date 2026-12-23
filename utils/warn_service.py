# -*- coding: utf-8 -*-
"""utils.warn_service — 到期预警业务唯一 owner（Sprint5 T19，R8）。

规格依据（PRD v1.2.3 R8 L576-602 + Sprint5 §3 T19 + §12.3 口径锚点，2026-08-27 拍板）：
- 三触发点（PRD L588，用户拍板按 PRD）：
  ① 周期到期（cycle→阈值天数：月40/季100/年400，一次性不触发；距最近发放超阈值未见新发放）
  ② 年龄边界（居民周岁 ≥ 项目 age_max）
  ③ 停发确认（项目停用但存在在册对象）
- 在册对象 = 项目下存在 status='正常' 的 subsidy_record 的居民；扫描排除死亡居民
- 幂等：同 (resident_id, project_id, warn_type) 已有 status='未处置' 则跳过
- 预警生成同步写 TodoItem（todo_type='warn'，related_id=warn_id，对齐 auto-reminder 范式）
- 死亡自动关闭（R8-E4）：close_warnings_for_death 由 resident.api_status 死亡分支同事务调用

owner map：预警判定/处置唯一落本模块（禁在 routes/ 内重写判定逻辑）。
"""
from __future__ import annotations

from datetime import date, datetime, timedelta

from models import Resident, SubsidyProject, SubsidyRecord, TodoItem, WarnRecord, db
from utils.care_age import calculate_age

# 周期 → 到期阈值天数（用户拍板：月40/季100/年400；一次性不触发）
CYCLE_DAYS = {'月': 40, '季': 100, '年': 400}

# warn_type 值（单源常量）
WARN_CYCLE = '周期到期'
WARN_AGE = '年龄边界'
WARN_STOP = '停发确认'
WARN_TYPES = (WARN_CYCLE, WARN_AGE, WARN_STOP)

# 状态值域（对齐详细设计 L372 注释）
STATUS_PENDING = '未处置'
STATUS_HANDLED = '已处置'
STATUS_CLOSED = '已关闭'

# todo 接入（todo_type='warn'，对齐 auto-reminder 范式）
TODO_TYPE_WARN = 'warn'
# 死亡自动关闭结果文案（R8-E4）
DEATH_RESULT = '已注销停发'


def cycle_overdue_days(project):
    """项目 cycle → 到期阈值天数；一次性/未知 → None（不触发周期到期）。"""
    return CYCLE_DAYS.get(project.cycle)


def _resident_ids_of_project(project_id):
    """在册居民 id 集合：该项目存在 status='正常' 发放记录的居民（去重）。"""
    rows = SubsidyRecord.query.filter(
        SubsidyRecord.project_id == project_id, SubsidyRecord.status == '正常'
    ).with_entities(SubsidyRecord.resident_id).distinct().all()
    return [r for (r,) in rows]


def _alive(resident):
    """扫描排除死亡居民（预警对象须在册且在世）。"""
    return resident is not None and resident.status != 'deceased'


def _sync_todo(warn):
    """预警生成时同步写 TodoItem（todo_type='warn'，related_id=warn.id）。"""
    resident = Resident.query.get(warn.resident_id)
    project = SubsidyProject.query.get(warn.project_id) if warn.project_id else None
    title = f"{resident.name if resident else '居民'}-{project.name if project else '补贴'}-{warn.warn_type}"
    db.session.add(TodoItem(
        title=title[:100],
        content=warn.trigger_reason or '',
        todo_type=TODO_TYPE_WARN,
        status='todo',
        related_id=warn.id,
    ))


def _pending_keys():
    """已存在未处置预警键集合 {(resident_id, project_id, warn_type)}（幂等判定）。"""
    rows = WarnRecord.query.filter(WarnRecord.status == STATUS_PENDING).with_entities(
        WarnRecord.resident_id, WarnRecord.project_id, WarnRecord.warn_type).all()
    return {(r, p, t) for (r, p, t) in rows}


def generate_warnings():
    """三触发点全量扫描 + 幂等生成预警（惰性巡检与 /warn/api/check 共用）。

    Patch 240：集合化批量查询——项目在册居民、居民基础信息、最近发放日期各一次加载；
    WarnRecord/TodoItem 用 bulk_insert_mappings 批量写入（单事务），消除 N+1。
    返回 {'new': 新增预警数}。
    """
    from models import db, Resident, SubsidyProject, SubsidyRecord, WarnRecord, TodoItem
    from sqlalchemy import func as _func
    pending = _pending_keys()
    created = 0

    projects = SubsidyProject.query.order_by(SubsidyProject.id.asc()).all()
    if not projects:
        return {'new': 0}
    project_ids = [p.id for p in projects]

    residents_by_project = {}
    all_resident_ids = set()
    for pid, rid in db.session.query(
        SubsidyRecord.project_id, SubsidyRecord.resident_id
    ).filter(
        SubsidyRecord.project_id.in_(project_ids),
        SubsidyRecord.status == '正常',
    ).distinct().all():
        if rid is None:
            continue
        residents_by_project.setdefault(pid, []).append(rid)
        all_resident_ids.add(rid)

    residents_info = {}
    if all_resident_ids:
        for rid, name, status, birth_date in Resident.query.filter(
            Resident.id.in_(all_resident_ids)
        ).with_entities(Resident.id, Resident.name, Resident.status, Resident.birth_date).all():
            residents_info[rid] = {'name': name, 'status': status, 'birth_date': birth_date}

    last_issue = {}
    for pid, rid, last_date in db.session.query(
        SubsidyRecord.project_id, SubsidyRecord.resident_id,
        _func.max(SubsidyRecord.issue_date),
    ).filter(
        SubsidyRecord.project_id.in_(project_ids),
        SubsidyRecord.status == '正常',
    ).group_by(SubsidyRecord.project_id, SubsidyRecord.resident_id).all():
        last_issue[(pid, rid)] = last_date

    def _as_date(value):
        if value is None:
            return None
        if isinstance(value, datetime):
            return value.date()
        if isinstance(value, date):
            return value
        try:
            return date.fromisoformat(str(value)[:10])
        except Exception:
            return None

    def _alive_info(rid):
        info = residents_info.get(rid)
        if info is None or info.get('status') == 'deceased':
            return None
        return info

    te = date.today()
    now_dt = datetime.now()
    pending_warns = []  # [(warn_row_dict, resident_name, project_name)]
    for p in projects:
        resident_ids = residents_by_project.get(p.id, [])
        # ③ 停发确认：项目停用但存在在册对象（PRD L588）
        if p.status == '停用':
            for rid in resident_ids:
                if (rid, p.id, WARN_STOP) in pending:
                    continue
                info = _alive_info(rid)
                if info is None:
                    continue
                pending_warns.append(({
                    'resident_id': rid, 'project_id': p.id, 'warn_type': WARN_STOP,
                    'trigger_reason': f'项目「{p.name}」已停用，仍有在册对象，请确认停发',
                    'status': STATUS_PENDING, 'create_time': now_dt,
                }, info.get('name'), p.name))
                pending.add((rid, p.id, WARN_STOP))
            continue

        if p.status != '启用':
            continue

        # ① 周期到期
        threshold = cycle_overdue_days(p)
        if threshold is not None:
            for rid in resident_ids:
                if (rid, p.id, WARN_CYCLE) in pending:
                    continue
                info = _alive_info(rid)
                if info is None:
                    continue
                last_date = _as_date(last_issue.get((p.id, rid)))
                if last_date is None:
                    continue
                days = (te - last_date).days
                if days > threshold:
                    pending_warns.append(({
                        'resident_id': rid, 'project_id': p.id, 'warn_type': WARN_CYCLE,
                        'trigger_reason': f'项目「{p.name}」距最近发放已{days}天'
                                          f'(周期{p.cycle}，阈值{threshold}天)，未见新发放',
                        'status': STATUS_PENDING, 'create_time': now_dt,
                    }, info.get('name'), p.name))
                    pending.add((rid, p.id, WARN_CYCLE))

        # ② 年龄边界
        if p.age_max is not None:
            for rid in resident_ids:
                if (rid, p.id, WARN_AGE) in pending:
                    continue
                info = _alive_info(rid)
                if info is None:
                    continue
                age = calculate_age(info.get('birth_date'))
                if age is not None and age >= p.age_max:
                    pending_warns.append(({
                        'resident_id': rid, 'project_id': p.id, 'warn_type': WARN_AGE,
                        'trigger_reason': f'年龄{age}已达项目「{p.name}」上限{p.age_max}',
                        'status': STATUS_PENDING, 'create_time': now_dt,
                    }, info.get('name'), p.name))
                    pending.add((rid, p.id, WARN_AGE))

    if pending_warns:
        created = len(pending_warns)
        max_warn_id = db.session.query(_func.max(WarnRecord.id)).scalar() or 0
        db.session.bulk_insert_mappings(WarnRecord, [row for row, _, _ in pending_warns])
        new_rows = WarnRecord.query.filter(WarnRecord.id > max_warn_id).with_entities(
            WarnRecord.id, WarnRecord.resident_id, WarnRecord.project_id, WarnRecord.warn_type
        ).all()
        id_map = {(rid, pid, wt): wid for wid, rid, pid, wt in new_rows}
        todo_rows = []
        for row, res_name, proj_name in pending_warns:
            wid = id_map.get((row['resident_id'], row['project_id'], row['warn_type']))
            if wid is None:
                continue
            title = (f"{res_name if res_name is not None else '居民'}-"
                     f"{proj_name if proj_name else '补贴'}-{row['warn_type']}")
            todo_rows.append({
                'title': title[:100],
                'content': row.get('trigger_reason') or '',
                'todo_type': TODO_TYPE_WARN,
                'status': 'todo',
                'related_id': wid,
                'created_at': now_dt,
            })
        if todo_rows:
            db.session.bulk_insert_mappings(TodoItem, todo_rows)
        db.session.commit()
    return {'new': created}


def handle_warning(warn_id, result=None, operator_id=None):
    """处置预警（未处置 → 已处置），同步 dismiss 关联 warn todo；幂等。"""
    warn = WarnRecord.query.get(warn_id)
    if not warn:
        return False, '预警不存在'
    if warn.status != STATUS_PENDING:
        return False, '预警已处置或已关闭'
    warn.status = STATUS_HANDLED
    warn.handle_result = result or '已处置'
    warn.handled_by = operator_id
    warn.handled_at = datetime.now()
    todo = TodoItem.query.filter_by(todo_type=TODO_TYPE_WARN, related_id=warn.id,
                                    status='todo').first()
    if todo:
        todo.status = 'dismissed'
        todo.completed_at = datetime.now()
        todo.completed_by = str(operator_id) if operator_id else ''
    db.session.commit()
    return True, '处置成功'


def close_warnings_for_death(resident_id):
    """死亡自动关闭（R8-E4）：该居民全部未处置预警 → 已关闭，dismiss 关联 todo；幂等。

    由 resident.api_status 置 deceased 分支同事务调用（不自行 commit 由调用方控制）。
    返回关闭条数。
    """
    warns = WarnRecord.query.filter_by(resident_id=resident_id, status=STATUS_PENDING).all()
    closed = 0
    for w in warns:
        w.status = STATUS_CLOSED
        w.handle_result = DEATH_RESULT
        w.handled_at = datetime.now()
        todo = TodoItem.query.filter_by(todo_type=TODO_TYPE_WARN, related_id=w.id,
                                        status='todo').first()
        if todo:
            todo.status = 'dismissed'
            todo.completed_at = datetime.now()
        closed += 1
    return closed


def overdue_warn_todo_ids():
    """7 日未处置的 warn 类 todo id 集合（US-1 二期口径：7 日未处置置顶标红）。"""
    cutoff = datetime.now() - timedelta(days=7)
    rows = TodoItem.query.filter(
        TodoItem.todo_type == TODO_TYPE_WARN,
        TodoItem.status == 'todo',
        TodoItem.created_at < cutoff,
    ).with_entities(TodoItem.id).all()
    return {r for (r,) in rows}
