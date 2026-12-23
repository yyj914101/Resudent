# -*- coding: utf-8 -*-
"""models/elder_subsidy.py — 高龄补贴明细物理表（167，按 身份证哈希 + 补贴月份 联合唯一）。"""
from datetime import datetime
from . import db


class ElderSubsidy(db.Model):
    """高龄补贴明细台账（适配《2026年高龄补贴明细》13 个真实业务字段）。

    数据粒度：按 (id_card_hash, subsidy_month) 联合唯一，支持按月多期留存与年度累计核算；
    列表默认展示最新补贴月份，切「全部月份」按人去重统计。
    身份证号与联系电话走 R12 字段级 Fernet 加密（明文列置 NULL）。
    """
    __tablename__ = 'elder_subsidy'
    id = db.Column(db.Integer, primary_key=True)

    name = db.Column(db.String(50), nullable=False, index=True)     # 1. 姓名
    gender = db.Column(db.String(10))                               # 2. 性别名称
    age = db.Column(db.Integer)                                     # 3. 年龄

    id_card = db.Column(db.String(18))                              # 4. 身份证号（置 NULL，仅 _enc 生效）
    id_card_enc = db.Column(db.Text)
    id_card_hash = db.Column(db.String(64), index=True)

    region_code = db.Column(db.String(40))                          # 5. 区划编码
    registered_address = db.Column(db.String(200))                  # 6. 户籍地址
    registered_detail_address = db.Column(db.String(255))           # 7. 户籍详细地址

    phone = db.Column(db.String(120))                               # 8. 联系电话（置 NULL，仅 _enc 生效）
    phone_enc = db.Column(db.Text)
    phone_hash = db.Column(db.String(64))

    total_amount = db.Column(db.Float, default=0.0)                 # 9. 补贴总额
    reissue_amount = db.Column(db.Float, default=0.0)               # 10. 补发金额
    standard_amount = db.Column(db.Float, default=0.0)              # 11. 补贴标准
    subsidy_month = db.Column(db.String(20), index=True)            # 12. 补贴月份（YYYY-MM）
    issue_status = db.Column(db.String(20), default='正常发放')     # 13. 发放状态

    ext_data = db.Column(db.Text)                                   # 预留扩展 JSON
    remark = db.Column(db.Text)
    status = db.Column(db.String(10), nullable=False, default='有效')
    invalid_reason = db.Column(db.String(100))
    created_at = db.Column(db.DateTime, default=datetime.now)
    updated_at = db.Column(db.DateTime, default=datetime.now, onupdate=datetime.now)

    __table_args__ = (
        db.Index('ix_elder_subsidy_id_month', 'id_card_hash', 'subsidy_month'),
    )
