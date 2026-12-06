# -*- coding: utf-8 -*-
"""models/retired_person.py — 退休人员独立物理表（Patch 171）。

按 id_card_hash 唯一去重；身份证号与联系电话走 R12 字段级 Fernet 加密（明文列置 NULL）。
原表 2023 期初标记（snap_in_resident / snap_in_medical）与系统实时关联状态
（resident_id / link_status / in_medical_insurance）分列存储，避免历史快照覆盖实时真值。
"""
from datetime import datetime
from . import db


class RetiredPerson(db.Model):
    """石垭社区退休人员台账（独立物理表 retired_persons）。"""

    __tablename__ = 'retired_persons'

    id = db.Column(db.Integer, primary_key=True)

    # 基础身份字段
    name = db.Column(db.String(50), nullable=False, index=True)
    gender = db.Column(db.String(10))

    # R12 加密字段（明文列置 NULL，仅 _enc / _hash 生效）
    id_card = db.Column(db.String(18))
    id_card_enc = db.Column(db.Text)
    id_card_hash = db.Column(db.String(64), unique=True, index=True)

    phone = db.Column(db.String(120))
    phone_enc = db.Column(db.Text)
    phone_hash = db.Column(db.String(64))

    # 退休与户籍信息
    retire_nature = db.Column(db.String(100))                  # 退休性质（原单位/类别）
    unit_type = db.Column(db.String(50), index=True)           # 单位类型（失地农民/企业/教育系统等）
    home_address = db.Column(db.String(255))                   # 家庭住址
    hukou_address = db.Column(db.String(255))                  # 户籍地址
    village_group = db.Column(db.String(30), index=True)       # 所在组（规范为 1组/2组/3组/4组）
    household_type = db.Column(db.String(40))                  # 户口类型

    # 原表期初静态快照（与系统实时关联状态严格隔离）
    snap_in_resident = db.Column(db.String(16), default='')    # 原表：是否在户籍表
    snap_in_medical = db.Column(db.String(16), default='')     # 原表：是否在医保表

    # 系统实时关联与校验状态
    resident_id = db.Column(db.Integer, index=True)            # 可空（非本社区户籍退休人员无主档）
    link_status = db.Column(db.String(30), default='未关联居民', index=True)
    in_medical_insurance = db.Column(db.String(20), default='未核验')
    verify_status = db.Column(db.String(30), default='正常', index=True)  # 正常 / 身份证异常

    # 生命周期软失效状态（175：接入死亡软失效与主档联动）
    status = db.Column(db.String(10), nullable=False, default='有效')
    invalid_reason = db.Column(db.String(100))

    # 扩展与审计字段
    remark = db.Column(db.Text)
    ext_data = db.Column(db.Text)                              # 预留扩展 JSON
    import_batch = db.Column(db.String(100))
    created_at = db.Column(db.DateTime, default=datetime.now)
    updated_at = db.Column(db.DateTime, default=datetime.now, onupdate=datetime.now)
