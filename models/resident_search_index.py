from datetime import datetime

from . import db


class ResidentSearchToken(db.Model):
    __tablename__ = 'resident_search_tokens'

    id = db.Column(db.Integer, primary_key=True, comment='记录编号')
    resident_id = db.Column(
        db.Integer,
        db.ForeignKey('residents.id', ondelete='CASCADE'),
        nullable=False,
        index=True,
        comment='关联居民编号',
    )
    field = db.Column(db.String(16), nullable=False, comment='索引字段')
    token_hash = db.Column(db.String(64), nullable=False, comment='片段摘要')
    resident = db.relationship('Resident', back_populates='search_tokens')

    __table_args__ = (
        db.UniqueConstraint(
            'resident_id',
            'field',
            'token_hash',
            name='uq_resident_search_token',
        ),
        db.Index(
            'ix_resident_search_token_lookup',
            'token_hash',
            'resident_id',
        ),
    )


class ResidentSearchIndexState(db.Model):
    __tablename__ = 'resident_search_index_state'

    id = db.Column(db.Integer, primary_key=True, comment='记录编号')
    key_fingerprint = db.Column(
        db.String(64),
        nullable=False,
        default='',
        comment='查询密钥指纹',
    )
    complete = db.Column(
        db.Boolean,
        nullable=False,
        default=False,
        comment='索引是否完整',
    )
    indexed_count = db.Column(
        db.Integer,
        nullable=False,
        default=0,
        comment='已索引居民数',
    )
    updated_at = db.Column(
        db.DateTime,
        nullable=False,
        default=datetime.now,
        onupdate=datetime.now,
        comment='更新时间',
    )
