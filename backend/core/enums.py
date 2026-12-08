"""Shared enumerations for BookGraph domain."""

from enum import StrEnum


class TaskStatus(StrEnum):
    PENDING = "PENDING"
    PARSING = "PARSING"
    PARSED = "PARSED"
    EXTRACTING = "EXTRACTING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class BookStatus(StrEnum):
    DRAFT = "DRAFT"
    READY = "READY"
    PROCESSING = "PROCESSING"
    FAILED = "FAILED"
    DELETED = "DELETED"


class ParseStatus(StrEnum):
    PENDING = "PENDING"
    PARSING = "PARSING"
    PARSED = "PARSED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class GraphStatus(StrEnum):
    PENDING = "PENDING"
    EXTRACTING = "EXTRACTING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class TaskType(StrEnum):
    PARSE = "PARSE"
    EXTRACT_GRAPH = "EXTRACT_GRAPH"
    VISION_ANNOTATE = "VISION_ANNOTATE"


class BlockType(StrEnum):
    HEADING = "heading"
    PARAGRAPH = "paragraph"
    FORMULA = "formula"
    TABLE = "table"
    IMAGE = "image"
    CAPTION = "caption"
    LIST = "list"
    CODE = "code"
    FOOTNOTE = "footnote"


class EntityType(StrEnum):
    CONCEPT = "Concept"
    ALGORITHM = "Algorithm"
    DATA_STRUCTURE = "DataStructure"
    TECHNOLOGY = "Technology"
    THEORY = "Theory"
    FORMULA = "Formula"
    METHOD = "Method"
    PERSON = "Person"


class RelationType(StrEnum):
    IS_A = "IS_A"
    PART_OF = "PART_OF"
    DEPENDS_ON = "DEPENDS_ON"
    IMPLEMENTS = "IMPLEMENTS"
    USES = "USES"
    CONTRASTS_WITH = "CONTRASTS_WITH"
    RELATED_TO = "RELATED_TO"
    DERIVED_FROM = "DERIVED_FROM"
    BELONGS_TO = "BELONGS_TO"
    EXPLAINS = "EXPLAINS"
    CALLS_BEFORE = "CALLS_BEFORE"
    REQUIRES_BEFORE = "REQUIRES_BEFORE"


class KnowledgeOrigin(StrEnum):
    SOURCE_BASED = "source_based"
    GRAPH_INFERRED = "graph_inferred"
    LLM_SUPPLEMENTED = "llm_supplemented"
    HUMAN_VERIFIED = "human_verified"


class ReviewStatus(StrEnum):
    PENDING = "pending"
    VERIFIED = "verified"
    REJECTED = "rejected"


class KnowledgeUnitType(StrEnum):
    DEFINITION = "definition"
    PRINCIPLE = "principle"
    PURPOSE = "purpose"
    PARAMETER = "parameter"
    EXAMPLE = "example"
    COMMON_MISTAKE = "common_mistake"
    PREREQUISITE_NOTE = "prerequisite_note"


class LearningDependencyType(StrEnum):
    REQUIRES_BEFORE = "REQUIRES_BEFORE"
    RECOMMENDED_BEFORE = "RECOMMENDED_BEFORE"


class EvidenceSourceType(StrEnum):
    PDF_BBOX = "pdf_bbox"
    EPUB_OFFSET = "epub_offset"
    BLOCK_QUOTE = "block_quote"


class TaskLogLevel(StrEnum):
    DEBUG = "DEBUG"
    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"
