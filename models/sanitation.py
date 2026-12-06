# -*- coding: utf-8 -*-
"""models/sanitation.py — 环卫工作双物理台账（168：清洁工花名册及路段 8 列 + 垃圾桶点位及负责人 6 列）。"""
from datetime import datetime
from . import db


class SanitationCleaner(db.Model):
    """清洁工花名册及路段（适配《清洁工花名册及路段.xlsx》表头第 2 行 · 8 列）。

    身份证号码与联系电话按 R12 字段级 Fernet 加密（明文列置 NULL）。
    """
    __tablename__ = 'sanitation_cleaners'
    id = db.Column(db.Integer, primary_key=True)
    serial_no = db.Column(db.Integer)
    name = db.Column(db.String(50), nullable=False, index=True)     # 路段保洁人
    id_card = db.Column(db.String(18))                              # 身份证号码（置 NULL，仅 _enc 生效）
    id_card_enc = db.Column(db.Text)
    id_card_hash = db.Column(db.String(64), index=True)
    phone = db.Column(db.String(120))                               # 联系电话（置 NULL，仅 _enc 生效）
    phone_enc = db.Column(db.Text)
    phone_hash = db.Column(db.String(64))
    road_section = db.Column(db.String(200))                        # 路段
    salary_standard = db.Column(db.Float, default=0.0)              # 工资标准（元/月）
    road_leader = db.Column(db.String(50))                          # 路段负责人
    remark = db.Column(db.Text)                                     # 备注
    status = db.Column(db.String(10), nullable=False, default='有效')
    created_at = db.Column(db.DateTime, default=datetime.now)
    updated_at = db.Column(db.DateTime, default=datetime.now, onupdate=datetime.now)


class SanitationBin(db.Model):
    """垃圾桶点位以及负责人（适配《垃圾桶点位以及负责人.xlsx》表头第 1 行 · 6 列）。

    电话按 R12 字段级 Fernet 加密（明文列置 NULL）。
    """
    __tablename__ = 'sanitation_bins'
    id = db.Column(db.Integer, primary_key=True)
    serial_no = db.Column(db.Integer)
    village_group = db.Column(db.String(60), index=True)            # 居民小组
    manager_name = db.Column(db.String(50), nullable=False)         # 清理责任人
    street_bins_desc = db.Column(db.String(255))                    # 负责街段垃圾箱及个数
    bin_count = db.Column(db.Integer, default=0)                    # 自动解析的垃圾箱个数
    phone = db.Column(db.String(120))                               # 电话（置 NULL，仅 _enc 生效）
    phone_enc = db.Column(db.Text)
    phone_hash = db.Column(db.String(64))
    remark = db.Column(db.Text)                                     # 备注
    status = db.Column(db.String(10), nullable=False, default='有效')
    created_at = db.Column(db.DateTime, default=datetime.now)
    updated_at = db.Column(db.DateTime, default=datetime.now, onupdate=datetime.now)
