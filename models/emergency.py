# -*- coding: utf-8 -*-
"""models/emergency.py — 应急管理三张核心物理台账（Patch 169）。

1. EmergencyTeam (emergency_teams) — 防汛减灾应急分队队员花名册（10 列，电话 R12 加密）
2. EmergencySupply (emergency_supplies) — 应急/消防/防汛三表同构归一物资总账
3. EmergencyDutySchedule (emergency_duty_schedules) — 防汛减灾/交通劝导同构 4 列值班表（电话 R12 加密）
"""
from datetime import datetime
from . import db


class EmergencyTeam(db.Model):
    __tablename__ = 'emergency_teams'

    id = db.Column(db.Integer, primary_key=True)
    seq_no = db.Column(db.String(20), default='')
    name = db.Column(db.String(60), nullable=False, index=True)       # 姓名
    gender = db.Column(db.String(10), default='')                     # 性别
    team_role = db.Column(db.String(60), default='')                  # 队内职务
    town = db.Column(db.String(80), default='')                       # 乡镇（街道）
    village = db.Column(db.String(80), default='')                    # 村（社区）
    phone_enc = db.Column(db.Text)                                    # 联系电话（R12 Fernet 密文）
    phone_hash = db.Column(db.String(64), index=True)                 # 联系电话 SHA-256
    unit_role = db.Column(db.String(100), default='')                 # 单位职务
    address = db.Column(db.String(200), default='')                   # 家庭住址
    rescue_skill = db.Column(db.String(100), default='', index=True)  # 救援特长
    created_by = db.Column(db.String(50), default='')
    created_at = db.Column(db.DateTime, default=datetime.now)
    updated_at = db.Column(db.DateTime, default=datetime.now, onupdate=datetime.now)


class EmergencySupply(db.Model):
    __tablename__ = 'emergency_supplies'

    id = db.Column(db.Integer, primary_key=True)
    category = db.Column(db.String(30), nullable=False, default='应急物资', index=True)  # 应急物资 | 消防物资 | 防汛减灾
    seq_no = db.Column(db.String(20), default='')
    name = db.Column(db.String(120), nullable=False, index=True)      # 名称
    quantity = db.Column(db.Integer, default=0)                       # 数量
    is_normal = db.Column(db.String(10), default='是')                # 是否正常（是/否）
    need_refill = db.Column(db.String(10), default='否')              # 是否增补（是/否）
    storage_location = db.Column(db.String(150), default='')          # 存放地点
    remark = db.Column(db.String(300), default='')                    # 备注
    created_by = db.Column(db.String(50), default='')
    created_at = db.Column(db.DateTime, default=datetime.now)
    updated_at = db.Column(db.DateTime, default=datetime.now, onupdate=datetime.now)


class EmergencyDutySchedule(db.Model):
    __tablename__ = 'emergency_duty_schedules'

    id = db.Column(db.Integer, primary_key=True)
    duty_type = db.Column(db.String(30), nullable=False, default='防汛减灾', index=True)  # 防汛减灾 | 交通劝导
    duty_year = db.Column(db.String(10), nullable=False, default='', index=True)         # 如 2025 / 2026
    duty_date = db.Column(db.String(30), nullable=False, index=True)                     # 日期（YYYY-MM-DD）
    week_label = db.Column(db.String(30), default='')                                    # 周数
    staff_name = db.Column(db.String(80), nullable=False)                                # 值班人员
    phone_enc = db.Column(db.Text)                                                       # 值班电话（R12 Fernet 密文）
    phone_hash = db.Column(db.String(64), index=True)                                    # 值班电话 SHA-256
    created_by = db.Column(db.String(50), default='')
    created_at = db.Column(db.DateTime, default=datetime.now)
    updated_at = db.Column(db.DateTime, default=datetime.now, onupdate=datetime.now)
