"""全领域企业知识库 V2 模块（独立 SQLite 卡片存储、语义分块、单向零重复脱敏分类与省额度选材）。"""

from app.enterprise_kb.models import (
    ALL_ASSET_KINDS,
    AUTO_POLICY_KINDS,
    AssetKind,
    CardStatus,
    ConfidenceLevel,
    KBCard,
    KBFileRecord,
    OfficialSourceRecord,
    ParsedBlock,
    PolicyConfig,
    SearchBudgetConfig,
    Volatility,
)

__all__ = [
    "ALL_ASSET_KINDS",
    "AUTO_POLICY_KINDS",
    "AssetKind",
    "CardStatus",
    "ConfidenceLevel",
    "KBCard",
    "KBFileRecord",
    "OfficialSourceRecord",
    "ParsedBlock",
    "PolicyConfig",
    "SearchBudgetConfig",
    "Volatility",
]
