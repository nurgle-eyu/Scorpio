"""Character & Expression Engine: CCv2/CCv3 cards, Lorebook, friction, pacing, anti-repetition."""

from companion_core.character.anti_repetition import AntiRepetitionMonitor, RepetitionAssessment
from companion_core.character.bundle_io import export_companion_bundle, export_companion_to_file
from companion_core.character.card_importer import (
    CardImportError,
    build_minimal_png,
    build_png_with_card,
    import_character_card,
    parse_character_card_bytes,
)
from companion_core.character.creator import (
    ConversationalCharacterCreator,
    CreationDraft,
    CreationSession,
)
from companion_core.character.engine import Phase2CharacterEngine
from companion_core.character.lorebook import (
    LorebookEngine,
    LorebookValidationError,
    parse_lorebook_entries,
)
from companion_core.character.pacing import split_multi_bubbles
from companion_core.character.persona_engine import DE_AI_SKILL_BLOCK, Phase1CharacterEngine
from companion_core.character.relationship import (
    RELATIONSHIP_STAGES,
    RelationshipEvolutionEngine,
)

__all__ = [
    "AntiRepetitionMonitor",
    "CardImportError",
    "ConversationalCharacterCreator",
    "CreationDraft",
    "CreationSession",
    "DE_AI_SKILL_BLOCK",
    "LorebookEngine",
    "LorebookValidationError",
    "Phase1CharacterEngine",
    "Phase2CharacterEngine",
    "RELATIONSHIP_STAGES",
    "RelationshipEvolutionEngine",
    "RepetitionAssessment",
    "build_minimal_png",
    "build_png_with_card",
    "export_companion_bundle",
    "export_companion_to_file",
    "import_character_card",
    "parse_character_card_bytes",
    "parse_lorebook_entries",
    "split_multi_bubbles",
]
