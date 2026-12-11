from . import db
from datetime import datetime


class OrganizationMember(db.Model):
    __tablename__ = 'organization_members'
    id = db.Column(db.Integer, primary_key=True)
    org_type = db.Column(db.String(50), nullable=False)  # 机构分类（党委成员/居委成员/居务监督委员会/居民小组长/居民代表/普通民兵）
    serial_no = db.Column(db.String(20))          # 180：原表序号
    name = db.Column(db.String(50), nullable=False)
    gender = db.Column(db.String(10))             # 180：性别
    age = db.Column(db.String(16))                # 180：年龄
    education = db.Column(db.String(40))          # 180：文化程度
    join_party_date = db.Column(db.String(30))    # 180：入党时间（A组·党委成员）
    position = db.Column(db.String(50))           # 职务/职位
    division = db.Column(db.Text)                 # 180：工作分工（A组·党委/居委）
    village_group = db.Column(db.String(40))      # 180：所在小组（B组·监委/小组长/代表）
    id_card = db.Column(db.String(18))
    id_card_enc = db.Column(db.Text)              # R12 字段级加密（密文）
    id_card_hash = db.Column(db.String(64))       # SHA-256 等值检索
    phone = db.Column(db.String(120))
    phone_enc = db.Column(db.Text)
    phone_hash = db.Column(db.String(64))
    politics_status = db.Column(db.String(20))
    start_date = db.Column(db.Date)               # 任职开始日期
    end_date = db.Column(db.Date)                 # 任职结束日期（空=现任）
    is_current = db.Column(db.Boolean, default=True)
    remark = db.Column(db.Text)                   # 180：备注
    extra_info = db.Column(db.Text)               # 150：非敏感扩展字段 JSON（民兵等专项扩展信息）
    source_table_code = db.Column(db.String(60))  # 150/180：来源表/工作表标识
    created_at = db.Column(db.DateTime, default=datetime.now)
    updated_at = db.Column(db.DateTime, default=datetime.now, onupdate=datetime.now)
